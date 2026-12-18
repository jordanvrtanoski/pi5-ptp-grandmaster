// SPDX-License-Identifier: GPL-2.0
/*
 * pps_rp1_poll - hardware-assisted PPS capture for Raspberry Pi 5 (RP1 GPIO)
 *
 * The 40-pin GPIOs of the Pi 5 live in RP1, behind PCIe, so an interrupt
 * timestamp includes several microseconds of variable delivery delay.
 * This module avoids the interrupt altogether:
 *
 *  1. An RP1 PIO state machine sees the edge itself and counts RP1 clock cycles
 *     (5 per loop, 25 ns). Shortly after the expected edge the CPU sends "pings"
 *     (posted FIFO write + read back, bracketed by the architected counter).
 *     The state machine returns its count at each ping, so
 *     edge = ping time - count.
 *  2. Straight after the pings the PHC of the Ethernet MAC is read the same way,
 *     which gives the PHC phase at the edge. With steer_phc=1 a second-order
 *     servo corrects the PHC after every pulse.
 *  3. Modes 0 and 1 also poll the GPIO with interrupts off (kept for
 *     comparison). In mode 2, the default, the CPU does not busy-wait.
 *
 * A reading that does not fit the prediction is dropped, never guessed.
 *
 * The remaining systematic error is the PCIe request/response asymmetry. For
 * the PPS source (system clock) it cannot exceed half a ping round trip
 * (~0.6 us). For the PHC it largely cancels, as pings and PHC reads take the
 * same path: at most half the difference of their round trips (~0.11 us)
 * remains if requests to both blocks are equally fast. See calib_ns.
 */
#include <linux/module.h>
#include <linux/kthread.h>
#include <linux/io.h>
#include <linux/pps_kernel.h>
#include <linux/timekeeping.h>
#include <linux/hrtimer.h>
#include <linux/sched.h>
#include <linux/delay.h>
#include <linux/debugfs.h>
#include <linux/seq_file.h>
#include <linux/spinlock.h>
#include <linux/math64.h>
#include <linux/irqflags.h>
#include <linux/pio_rp1.h>
#include <linux/posix-clock.h>
#include <linux/timex.h>
#include <linux/fs.h>
#include <linux/thermal.h>
#include <clocksource/arm_arch_timer.h>
#include <asm/arch_timer.h>

#define DRV "pps_rp1_poll"

static ulong rio_phys = 0x1f000e0000UL;
module_param(rio_phys, ulong, 0444);
static uint in_off = 0x8;
module_param(in_off, uint, 0444);
static ulong pio_phys = 0x1f00178000UL;
module_param(pio_phys, ulong, 0444);
static uint gpio = 18;
module_param(gpio, uint, 0444);
static uint cpu = 3;
module_param(cpu, uint, 0444);
static uint window_ns = 20000;
module_param(window_ns, uint, 0644);
static uint acq_window_ns = 400000;
module_param(acq_window_ns, uint, 0644);
static uint wake_early_us = 300;
module_param(wake_early_us, uint, 0644);
static int calib_ns;
module_param(calib_ns, int, 0644);
MODULE_PARM_DESC(calib_ns, "Constant added to every timestamp (antenna cable, link asymmetry)");
static bool use_pio = true;
module_param(use_pio, bool, 0444);
static uint mode = 2;
module_param(mode, uint, 0644);
MODULE_PARM_DESC(mode, "0 = polling only, 1 = polling + PIO, 2 = PIO only (no busy polling)");
static uint late_us = 50;
module_param(late_us, uint, 0644);
MODULE_PARM_DESC(late_us, "mode 2: query the state machine this long after the expected edge");
static bool pio_func;
module_param(pio_func, bool, 0444);
MODULE_PARM_DESC(pio_func, "Switch the pin to the PIO function (only if PIO cannot see it otherwise)");
static uint debug_pulses;
module_param(debug_pulses, uint, 0644);

static ulong pulses, misses, acquisitions, pio_ok, pio_bad, late_recovered, skipped;
module_param(skipped, ulong, 0444);
static int last_miss;
module_param(late_recovered, ulong, 0444);
module_param(last_miss, int, 0444);
module_param(pulses, ulong, 0444);
module_param(misses, ulong, 0444);
module_param(acquisitions, ulong, 0444);
module_param(pio_ok, ulong, 0444);
module_param(pio_bad, ulong, 0444);

static void __iomem *rio_in, *pio_fifo;
static u32 pin_mask, freq;
static struct pps_device *pps;
static struct task_struct *thr;
static struct dentry *dbg_dir;

/* ---------- PIO ---------- */
#define PIO_CLK_PS	5000	/* 200 MHz RP1 clk_sys */
#define LOOP_CYC	5	/* cycles per counting iteration */
#define HIT_EXTRA_CYC	2	/* additional cycles in an iteration that reports */
#define PIPE_PS		12500	/* input sync + start-up minus mean half loop */
#define N_PINGS		24

static struct rp1_pio_client *pio;
static int sm = -1;
static uint prog_off;
static uint16_t prog_ins[12];
static pio_program_t prog = { .instructions = prog_ins, .length = 12, .origin = 0 };
static pio_sm_config sm_cfg;

struct ping { u64 c0, c1; u32 x; };

static void build_program(void)
{
	prog_ins[0]  = pio_encode_wait_pin(false, 0);		/* wait for low */
	prog_ins[1]  = pio_encode_wait_pin(true, 0);		/* PPS edge */
	prog_ins[2]  = pio_encode_mov_not(pio_x, pio_null);	/* x = ~0 */
	prog_ins[3]  = pio_encode_jmp_pin(5);			/* loop: still high? */
	prog_ins[4]  = pio_encode_jmp(0);			/* pulse over, re-arm */
	prog_ins[5]  = pio_encode_pull(false, false);		/* empty: osr = x */
	prog_ins[6]  = pio_encode_mov(pio_y, pio_osr);
	prog_ins[7]  = pio_encode_jmp_x_ne_y(9);		/* ping (0) arrived */
	prog_ins[8]  = pio_encode_jmp_x_dec(3);
	prog_ins[9]  = pio_encode_mov(pio_isr, pio_x);		/* report count */
	prog_ins[10] = pio_encode_push(false, false);
	prog_ins[11] = pio_encode_jmp_x_dec(3);
}

static void pio_reset_sm(void)
{
	pio_sm_set_enabled(pio, sm, false);
	pio_sm_clear_fifos(pio, sm);
	pio_sm_init(pio, sm, prog_off, &sm_cfg);
	pio_sm_set_enabled(pio, sm, true);
}

static void pio_teardown(void)
{
	if (IS_ERR_OR_NULL(pio))
		return;
	if (sm >= 0) {
		pio_sm_set_enabled(pio, sm, false);
		pio_remove_program(pio, &prog, prog_off);
		pio_sm_unclaim(pio, sm);
	}
	pio_close(pio);
	pio = NULL;
	sm = -1;
}

static int pio_setup(void)
{
	build_program();
	pio = pio_open();
	if (IS_ERR_OR_NULL(pio))
		return pio ? PTR_ERR(pio) : -ENODEV;
	sm = pio_claim_unused_sm(pio, false);
	if (sm < 0)
		goto err;
	/* jump targets are absolute, so the program must sit at offset 0 */
	prog_off = pio_add_program(pio, &prog);
	if (prog_off != 0) {
		pio_sm_unclaim(pio, sm);
		sm = -1;
		goto err;
	}
	if (pio_func)
		pio_gpio_set_function(pio, gpio, GPIO_FUNC_PIO);

	sm_cfg = pio_get_default_sm_config();
	sm_config_set_wrap(&sm_cfg, 0, 11);
	sm_config_set_in_pins(&sm_cfg, gpio);
	sm_config_set_jmp_pin(&sm_cfg, gpio);
	sm_config_set_clkdiv_int_frac(&sm_cfg, 1, 0);
	pio_reset_sm();
	if (pio_get_error(pio))
		goto err;
	return 0;
err:
	pio_teardown();
	return -EBUSY;
}

/* ---------- time helpers ---------- */
static inline u64 cnt(void)
{
	return arch_timer_read_counter();
}

static inline u64 ns_to_cyc(u64 ns)
{
	return mul_u64_u32_div(ns, freq, NSEC_PER_SEC);
}

static inline u32 cyc_to_ns(u64 c)
{
	return (u32)mul_u64_u32_div(c, NSEC_PER_SEC, freq);
}

/* half counter cycles -> picoseconds, for small signed differences */
static inline s64 half_to_ps(s64 h)
{
	return div_s64(h * 1000000LL, (2 * freq) / 1000000);
}

/* ---------- PHC (RP1 Ethernet MAC clock) ---------- */
/*
 * The PHC nanosecond register is read straight after the pings, over the same
 * PCIe link, giving the PHC phase at the PPS edge. With steer_phc=1 a
 * second-order servo corrects the PHC frequency after every pulse, so the CPU
 * crystal and CLOCK_REALTIME are not part of the PTP time path at all (they
 * only select which second it is). Do not run phc2sys on this PHC then.
 */
static bool steer_phc;
module_param(steer_phc, bool, 0644);
static char *phc_dev = "/dev/ptp0";
module_param(phc_dev, charp, 0444);
static ulong phc_tn_phys = 0x1f001001d4UL;	/* GEM_TN */
module_param(phc_tn_phys, ulong, 0444);
static int tai_offset = 37;
module_param(tai_offset, int, 0644);
static uint gain_permille = 600;
module_param(gain_permille, uint, 0644);
static int phc_off_ns, phc_freq_ppb;
module_param(phc_off_ns, int, 0444);
module_param(phc_freq_ppb, int, 0444);
static ulong phc_steps;
static unsigned long last_pulse_jiffies;
static int age_get(char *buf, const struct kernel_param *kp)
{
	return sysfs_emit(buf, "%ld\n", last_pulse_jiffies ?
			  (long)(jiffies - last_pulse_jiffies) / HZ : -1L);
}
static const struct kernel_param_ops age_ops = { .get = age_get };
module_param_cb(pulse_age_s, &age_ops, NULL, 0444);
module_param(phc_steps, ulong, 0444);

#define N_PHC		16
#define STEP_NS		20000
static void __iomem *phc_tn;
static struct file *phc_file;

static struct posix_clock *phc_clk(void)
{
	struct posix_clock_context *ctx;

	if (!phc_file) {
		struct file *f = filp_open(phc_dev, O_RDWR, 0);

		if (IS_ERR(f))
			return NULL;
		phc_file = f;
	}
	ctx = phc_file->private_data;
	return ctx ? ctx->clk : NULL;
}

struct phc_read { u64 c0, c1; u32 ns; };

/* Interrupts must be off. */
static void read_phc(struct phc_read *q)
{
	int i;

	for (i = 0; i < N_PHC; i++) {
		q[i].c0 = cnt();
		q[i].ns = readl(phc_tn) & GENMASK(29, 0);
		q[i].c1 = cnt();
	}
}

/* PHC phase at the edge (@base2 half cycles + @fine_ps) within +-0.5 s */
static s32 phc_phase(const struct phc_read *q, u64 base2, s64 fine_ps)
{
	u64 best = U64_MAX;
	s64 sum = 0, e, e0 = 0;
	int i, n = 0;

	for (i = 0; i < N_PHC; i++)
		best = min(best, q[i].c1 - q[i].c0);
	for (i = 0; i < N_PHC; i++) {
		if (q[i].c1 - q[i].c0 > best + 2)
			continue;
		e = (s64)q[i].ns * 1000 -
		    (half_to_ps((s64)(q[i].c0 + q[i].c1 - base2)) - fine_ps);
		if (!n)
			e0 = e;
		/* unwrap against the first sample */
		if (e - e0 > 500000000000LL)
			e -= 1000000000000LL;
		else if (e - e0 < -500000000000LL)
			e += 1000000000000LL;
		sum += e;
		n++;
	}
	e = div_s64(div_s64(sum, n), 1000);
	if (e > 500000000)
		e -= 1000000000;
	else if (e < -500000000)
		e += 1000000000;
	return (s32)e;
}

/*
 * Lab simulation: deliberately move the PHC away from GPS. The servo keeps
 * holding the PHC, but to a target offset that can be stepped and ramped.
 * Only the PHC (PTP) is affected, the PPS source for the system clock is not.
 */
#define SIM_MAX_PS	100000000000LL		/* 100 ms */
static int sim_rate_ppb;			/* requested frequency offset */
module_param(sim_rate_ppb, int, 0644);
#define SIM_NO_GOTO	S64_MAX
static atomic64_t sim_goto_req = ATOMIC64_INIT(SIM_NO_GOTO);	/* absolute offset, ns */
static int sim_rate;				/* in force */
static s64 sim_target_ps;

static int sim_goto_set(const char *val, const struct kernel_param *kp)
{
	long long v;

	if (kstrtoll(val, 0, &v) || abs(v) > SIM_MAX_PS / 1000)
		return -EINVAL;
	atomic64_set(&sim_goto_req, v);
	return 0;
}
static const struct kernel_param_ops sim_goto_ops = { .set = sim_goto_set };
module_param_cb(sim_goto_ns, &sim_goto_ops, NULL, 0200);

static int sim_reset_set(const char *val, const struct kernel_param *kp)
{
	WRITE_ONCE(sim_rate_ppb, 0);
	atomic64_set(&sim_goto_req, 0);
	return 0;
}
static const struct kernel_param_ops sim_reset_ops = { .set = sim_reset_set };
module_param_cb(sim_reset, &sim_reset_ops, NULL, 0200);

static int sim_offset_get(char *buf, const struct kernel_param *kp)
{
	return sysfs_emit(buf, "%lld\n", div_s64(READ_ONCE(sim_target_ps), 1000));
}
static const struct kernel_param_ops sim_offset_ops = { .get = sim_offset_get };
module_param_cb(sim_offset_ns, &sim_offset_ops, NULL, 0444);

/* Once per pulse, before steering: account for the ramp, take over a new rate. */
static void sim_advance(u64 edge)
{
	static u64 last;
	s64 dt = last ? div64_u64(edge - last + freq / 2, freq) : 1;

	last = edge;
	sim_target_ps += (s64)sim_rate * 1000 * clamp_t(s64, dt, 0, 60);
	sim_rate = clamp(READ_ONCE(sim_rate_ppb), -100000, 100000);
	if (abs(sim_target_ps) > SIM_MAX_PS)
		sim_rate = 0;
}

/* Once per pulse, after steering. */
static void sim_apply_step(void)
{
	struct __kernel_timex tx = { .modes = ADJ_SETOFFSET | ADJ_NANO };
	struct posix_clock *clk;
	struct timespec64 c;
	s64 step, to = atomic64_xchg(&sim_goto_req, SIM_NO_GOTO);

	if (to == SIM_NO_GOTO)
		return;
	step = div_s64(to * 1000 - sim_target_ps, 1000);
	if (!step) {
		sim_target_ps = to * 1000;
		return;
	}
	clk = phc_clk();
	if (!clk || !READ_ONCE(steer_phc))
		return;
	c = ns_to_timespec64(step);
	tx.time.tv_sec = c.tv_sec;
	tx.time.tv_usec = c.tv_nsec;
	if (!clk->ops.clock_adjtime(clk, &tx))
		sim_target_ps = to * 1000;
}

static int phc_set_freq(struct posix_clock *clk, s64 ppb)
{
	struct __kernel_timex tx = { .modes = ADJ_FREQUENCY };

	ppb = clamp_t(s64, ppb + sim_rate, -400000, 400000);
	tx.freq = div_s64(ppb * 65536, 1000);
	phc_freq_ppb = ppb;
	return clk->ops.clock_adjtime(clk, &tx);
}

static bool steer_active, steer_stepped;
static s64 f_int;		/* long-term PHC frequency correction, ppb * 1024 */

/*
 * Temperature feed-forward for GPS loss. Crystal frequency is modelled as
 * tc1 * T40 + tc2 * T240, with T40/T240 the CPU temperature low-passed with
 * 40 s and 240 s. Only the change since the pulses stopped is used. The
 * coefficients (milli-ppb per degree C) were fitted on this board.
 */
static bool temp_comp = true;
module_param(temp_comp, bool, 0644);
static int tc1_mppb = -5160, tc2_mppb = -20990;
module_param(tc1_mppb, int, 0644);
module_param(tc2_mppb, int, 0644);
static bool coast_test;
module_param(coast_test, bool, 0644);
MODULE_PARM_DESC(coast_test, "Behave as if GPS were lost, but keep logging the true PHC offset");

/*
 * Learned drift model for GPS loss. A helper in user space (ptp-gm-holdover)
 * learns, while GPS is present, how the crystal follows the board's sensors.
 * About once a second it writes its current prediction of the frequency
 * correction here, in milli-ppb. Only the change of that value since the
 * pulses stopped is applied. Without a fresh value the built-in temperature
 * model above is used, so a stopped helper never leaves the clock without
 * a correction.
 */
static bool ext_comp = true;
module_param(ext_comp, bool, 0644);
MODULE_PARM_DESC(ext_comp, "Use the learned drift model of ptp-gm-holdover while GPS is lost");
static uint ext_max_age_s = 15;
module_param(ext_max_age_s, uint, 0644);
MODULE_PARM_DESC(ext_max_age_s, "A learned prediction older than this is not used");
static uint ext_limit_ppb = 3000;
module_param(ext_limit_ppb, uint, 0644);
MODULE_PARM_DESC(ext_limit_ppb, "Largest correction the learned model may apply");
static ulong ext_used;
module_param(ext_used, ulong, 0444);
static int coast_src;		/* 0 following GPS, 1 built-in model, 2 learned model */
module_param(coast_src, int, 0444);
static int ext_val;		/* milli-ppb */
static unsigned long ext_jiffies;
static bool ext_seen;

static int ext_set(const char *val, const struct kernel_param *kp)
{
	int v, ret = kstrtoint(val, 10, &v);

	if (ret)
		return ret;
	WRITE_ONCE(ext_val, v);
	WRITE_ONCE(ext_jiffies, jiffies);
	WRITE_ONCE(ext_seen, true);
	return 0;
}

static int ext_get(char *buf, const struct kernel_param *kp)
{
	return sysfs_emit(buf, "%d\n", READ_ONCE(ext_val));
}
static const struct kernel_param_ops ext_ops = { .set = ext_set, .get = ext_get };
module_param_cb(ext_mppb, &ext_ops, NULL, 0644);

static bool ext_fresh(void)
{
	return READ_ONCE(ext_seen) &&
	       time_before(jiffies, READ_ONCE(ext_jiffies) +
				    (unsigned long)READ_ONCE(ext_max_age_s) * HZ);
}

static struct thermal_zone_device *tz;
static bool temp_valid;
static s64 t40, t240;			/* milli-degC * 1024 */
static s64 f_ema, m_ema;		/* ppb * 1024, ~20 s averages while locked */
static bool ema_valid;
static s64 x_ema;			/* learned prediction, milli-ppb, same average */
static bool x_valid;
/* one GPS loss: which model is in use, what the learned one had added, built-in reference */
static bool coasting, c_ext;
static s64 c_hold, c_mref;		/* ppb * 1024 */

/* modelled crystal frequency, ppb * 1024 (arbitrary constant offset) */
static s64 temp_model(void)
{
	return div_s64(t40 * tc1_mppb + t240 * tc2_mppb, 1000000);
}

static void temp_update(void)
{
	static unsigned long last;
	s64 t, dt;
	int mc;

	if (IS_ERR_OR_NULL(tz)) {
		tz = thermal_zone_get_zone_by_name("cpu-thermal");
		if (IS_ERR(tz))
			return;
	}
	if (thermal_zone_get_temp(tz, &mc))
		return;
	t = (s64)mc * 1024;
	if (!temp_valid) {
		t40 = t240 = t;
		temp_valid = true;
	} else {
		dt = min_t(s64, jiffies_to_msecs(jiffies - last), 20000);
		t40 += div_s64((t - t40) * dt, 40000 + dt);
		t240 += div_s64((t - t240) * dt, 240000 + dt);
	}
	last = jiffies;
}

/* No usable pulse: run on the learned rate, corrected for temperature change. */
static void steer_coast(void)
{
	struct posix_clock *clk;
	s64 f;

	if (!steer_active || !READ_ONCE(steer_phc))
		return;
	f = ema_valid ? f_ema : f_int;
	if (ema_valid) {
		bool fresh = READ_ONCE(ext_comp) && x_valid && ext_fresh();

		if (!coasting) {
			coasting = true;
			c_ext = fresh;
			c_hold = 0;
			c_mref = m_ema;
		}
		if (c_ext && !fresh) {
			/* the helper went away: keep what it had added, go on with the built-in model */
			c_ext = false;
			c_mref = temp_model();
		}
		if (c_ext) {
			s64 lim = (s64)READ_ONCE(ext_limit_ppb) * 1024;

			c_hold = clamp(div_s64(((s64)READ_ONCE(ext_val) - x_ema) * 1024, 1000), -lim, lim);
			ext_used++;
			f += c_hold;
		} else {
			f += c_hold;
			if (temp_valid && READ_ONCE(temp_comp))
				f -= temp_model() - c_mref;
		}
		coast_src = c_ext ? 2 : 1;
	}
	clk = phc_clk();
	if (clk)
		phc_set_freq(clk, div_s64(f, 1024));
}

static void steer(s32 off, u64 edge)
{
	static u64 last;
	struct posix_clock *clk;
	s64 a = min(gain_permille, 1000U), b, dt;

	coasting = false;
	coast_src = 0;
	if (!READ_ONCE(steer_phc)) {
		steer_active = false;
		return;
	}
	clk = phc_clk();
	if (!clk)
		return;

	if (!steer_active) {
		struct __kernel_timex tx = {};

		if (clk->ops.clock_adjtime(clk, &tx))
			return;
		f_int = div_s64((s64)tx.freq * 1000 * 1024, 65536);
		steer_active = true;
		ema_valid = false;
		steer_stepped = false;
		last = 0;
	}
	dt = last ? div64_u64(edge - last + freq / 2, freq) : 1;
	last = edge;
	if (dt < 1 || dt > 60)
		dt = 1;

	/* whole seconds, checked against the (NTP/NMEA-numbered) system clock */
	if (abs(off) > STEP_NS || !(pulses % 8)) {
		struct timespec64 ts, rt;
		s64 d;

		clk->ops.clock_gettime(clk, &ts);
		ktime_get_real_ts64(&rt);
		d = timespec64_to_ns(&ts) - timespec64_to_ns(&rt) - tai_offset * (s64)NSEC_PER_SEC;
		d = div_s64(d - off + (d - off >= 0 ? 500000000 : -500000000), NSEC_PER_SEC);
		if (d || abs(off) > STEP_NS) {
			s64 corr;

			/* still far off one interval after a step: that is frequency error */
			if (steer_stepped && abs(off) < 1000000) {
				f_int -= div_s64((s64)off * 1024, dt);
				f_int = clamp_t(s64, f_int, -300000LL * 1024, 300000LL * 1024);
				phc_set_freq(clk, div_s64(f_int, 1024));
			}
			steer_stepped = true;
			corr = -(d * (s64)NSEC_PER_SEC + off);
			struct __kernel_timex tx = { .modes = ADJ_SETOFFSET | ADJ_NANO };
			struct timespec64 c;

			c = ns_to_timespec64(corr);
			tx.time.tv_sec = c.tv_sec;
			tx.time.tv_usec = c.tv_nsec;
			clk->ops.clock_adjtime(clk, &tx);
			phc_steps++;
			pr_info(DRV ": stepped PHC by %lld ns\n", corr);
			return;
		}
	}
	steer_stepped = false;

	b = div_s64(a * a, 2000 - a);
	f_int -= div_s64(div_s64((s64)off * 1024 * b, 1000), dt);
	f_int = clamp_t(s64, f_int, -300000LL * 1024, 300000LL * 1024);
	phc_set_freq(clk, div_s64(f_int - div_s64((s64)off * 1024 * a, 1000), 1024));

	/* averages for coasting, only while properly locked */
	if (abs(off) < 500) {
		if (!ema_valid) {
			f_ema = f_int;
			m_ema = temp_model();
			ema_valid = true;
			x_valid = false;
		} else {
			f_ema += div_s64(f_int - f_ema, 20);
			m_ema += div_s64(temp_model() - m_ema, 20);
		}
		if (!ext_fresh()) {
			x_valid = false;
		} else if (!x_valid) {
			x_ema = READ_ONCE(ext_val);
			x_valid = true;
		} else {
			x_ema += div_s64((s64)READ_ONCE(ext_val) - x_ema, 20);
		}
	}
}

/*
 * Receiver-reported pulse rounding error (u-blox TIM-TP qErr), written by
 * user space ahead of each pulse as "<UTC second> <ps>". The true second is
 * at edge + qErr. A value is only used for exactly the second it names.
 */
static bool qerr_comp = true;
module_param(qerr_comp, bool, 0644);
static ulong qerr_used, qerr_missing;
module_param(qerr_used, ulong, 0444);
module_param(qerr_missing, ulong, 0444);
static struct { s64 sec; int ps; } qerr_tab[4];
static DEFINE_SPINLOCK(qerr_lock);

static int qerr_set(const char *val, const struct kernel_param *kp)
{
	unsigned long flags;
	long long sec;
	int ps;

	if (sscanf(val, "%lld %d", &sec, &ps) != 2 || sec <= 0 || abs(ps) > 50000)
		return -EINVAL;
	spin_lock_irqsave(&qerr_lock, flags);
	qerr_tab[sec & 3].sec = sec;
	qerr_tab[sec & 3].ps = ps;
	spin_unlock_irqrestore(&qerr_lock, flags);
	return 0;
}
static const struct kernel_param_ops qerr_ops = { .set = qerr_set };
module_param_cb(qerr, &qerr_ops, NULL, 0200);

static bool qerr_get(s64 real_ns, int *ps)
{
	s64 sec = div_s64(real_ns + NSEC_PER_SEC / 2, NSEC_PER_SEC);
	unsigned long flags;
	bool ok;

	spin_lock_irqsave(&qerr_lock, flags);
	ok = qerr_tab[sec & 3].sec == sec;
	*ps = ok ? qerr_tab[sec & 3].ps : 0;
	spin_unlock_irqrestore(&qerr_lock, flags);
	return ok;
}

/* ---------- log ---------- */
#define LOG_N 4096
struct log_ent {
	s64 real_ns;
	u32 gap_ns;		/* coarse bracket width */
	s32 coarse_minus_fine;	/* ns */
	u32 spread_ns;		/* disagreement between pings of this pulse */
	u32 rtt_ns;		/* fastest ping */
	u32 used;		/* pings used, 0 = coarse fallback */
	s64 raw_ps;		/* edge on the free-running counter */
	s32 phc_off;		/* PHC minus GPS at the edge, ns */
	s32 phc_freq;		/* correction in force before the edge, ppb */
	s32 qerr_ps;		/* receiver rounding error, S32_MIN = unknown */
};
static struct log_ent *logbuf;
static unsigned int log_head, log_cnt;
static DEFINE_SPINLOCK(log_lock);

static void log_pulse(const struct log_ent *e)
{
	unsigned long flags;

	spin_lock_irqsave(&log_lock, flags);
	logbuf[log_head] = *e;
	log_head = (log_head + 1) % LOG_N;
	if (log_cnt < LOG_N)
		log_cnt++;
	spin_unlock_irqrestore(&log_lock, flags);
}

static int log_show(struct seq_file *m, void *v)
{
	struct log_ent *tmp;
	unsigned int i, n, start;
	unsigned long flags;

	tmp = kvmalloc_array(LOG_N, sizeof(*tmp), GFP_KERNEL);
	if (!tmp)
		return -ENOMEM;
	spin_lock_irqsave(&log_lock, flags);
	n = log_cnt;
	start = (log_head + LOG_N - n) % LOG_N;
	for (i = 0; i < n; i++)
		tmp[i] = logbuf[(start + i) % LOG_N];
	spin_unlock_irqrestore(&log_lock, flags);

	seq_puts(m, "# real_ns gap_ns coarse_minus_fine_ns ping_spread_ns ping_rtt_ns pings_used raw_ps phc_off_ns phc_freq_ppb qerr_ps\n");
	for (i = 0; i < n; i++)
		seq_printf(m, "%lld %u %d %u %u %u %lld %d %d %d\n", tmp[i].real_ns, tmp[i].gap_ns,
			   tmp[i].coarse_minus_fine, tmp[i].spread_ns,
			   tmp[i].rtt_ns, tmp[i].used, tmp[i].raw_ps,
			   tmp[i].phc_off, tmp[i].phc_freq, tmp[i].qerr_ps);
	kvfree(tmp);
	return 0;
}
DEFINE_SHOW_ATTRIBUTE(log);

/* ---------- capture ---------- */
struct sample { u64 c0, c1; };

/* Interrupts must be off. readl() orders the next counter read after the load. */
static int poll_window(u64 end, struct sample *lo, struct sample *hi)
{
	bool have_lo = false;
	u64 c0, c1;
	u32 v;

	do {
		c0 = cnt();
		v = readl(rio_in);
		c1 = cnt();
		if (v & pin_mask) {
			if (!have_lo)
				return -EAGAIN;
			hi->c0 = c0;
			hi->c1 = c1;
			return 0;
		}
		lo->c0 = c0;
		lo->c1 = c1;
		have_lo = true;
	} while ((s64)(c1 - end) < 0);
	return -ETIMEDOUT;
}

/* Interrupts must be off. The read back cannot overtake the posted write. */
static void do_pings(struct ping *p)
{
	int i;

	for (i = 0; i < N_PINGS; i++) {
		p[i].c0 = cnt();
		writel_relaxed(0, pio_fifo + 4 * sm);
		readl(rio_in);
		p[i].c1 = cnt();
		p[i].x = readl(pio_fifo + 0x10 + 4 * sm);
	}
}

/*
 * Edge relative to @base2 (half cycles) in ps. Uses only pings whose round
 * trip is within 2 counter ticks of the fastest. Returns pings used, 0 = bad.
 */
static int evaluate_pings(const struct ping *p, u64 base2, s64 gap_ps,
			  s64 *edge_ps, u32 *spread_ns, u32 *rtt_ns)
{
	s64 e, sum = 0, mn = S64_MAX, mx = S64_MIN;
	u64 best = U64_MAX;
	int i, n = 0;

	for (i = 0; i < N_PINGS; i++)
		best = min(best, p[i].c1 - p[i].c0);
	for (i = 0; i < N_PINGS; i++) {
		u64 iters = (u32)~p[i].x;

		if (p[i].c1 - p[i].c0 > best + 2)
			continue;
		if (iters > 1000000)
			return 0;
		e = half_to_ps((s64)(p[i].c0 + p[i].c1 - base2)) -
		    (s64)(iters * LOOP_CYC + i * HIT_EXTRA_CYC) * PIO_CLK_PS - PIPE_PS;
		sum += e;
		mn = min(mn, e);
		mx = max(mx, e);
		n++;
	}
	*edge_ps = div_s64(sum, n);
	*spread_ns = (u32)div_s64(mx - mn, 1000);
	*rtt_ns = cyc_to_ns(best);
	/* must fall in the coarse bracket (+-200 ns); base2 is its midpoint */
	if (abs(*edge_ps) > gap_ps / 2 + 200000 || mx - mn > 300000)
		return 0;
	return n;
}

static int acquire(u64 *edge)
{
	u64 deadline = cnt() + 3ULL * freq, lo_c0 = 0, c0, c1;
	bool have_lo = false;

	while (!kthread_should_stop()) {
		c0 = cnt();
		if (readl(rio_in) & pin_mask) {
			c1 = cnt();
			if (have_lo) {
				*edge = lo_c0 + (c1 - lo_c0) / 2;
				return 0;
			}
		} else {
			have_lo = true;
			lo_c0 = c0;
		}
		if ((s64)(c0 - deadline) > 0)
			return -ETIMEDOUT;
		usleep_range(20, 40);
	}
	return -EINTR;
}

static void sleep_until_cyc(u64 target)
{
	u64 now = cnt(), early = ns_to_cyc(wake_early_us * 1000ULL);

	if ((s64)(target - now) > (s64)early) {
		ktime_t kt = ns_to_ktime(mul_u64_u32_div(target - now - early,
							 NSEC_PER_SEC, freq));

		set_current_state(TASK_INTERRUPTIBLE);
		if (!kthread_should_stop())
			schedule_hrtimeout(&kt, HRTIMER_MODE_REL);
		__set_current_state(TASK_RUNNING);
	}
}

static int capture_thread(void *arg)
{
	const u64 one_s = freq;
	u64 next = 0, prev_edge = 0, period = one_s, w = 0, edge;
	unsigned int consec_miss = 0, tries = 0;
	bool locked = false;

	sched_set_fifo(current);

	while (!kthread_should_stop()) {
		struct system_time_snapshot snap;
		struct pps_event_time ev = {};
		static struct ping pings[N_PINGS];	/* one thread only */
		static struct phc_read phcr[N_PHC];
		struct log_ent ent = {};
		struct sample lo, hi;
		unsigned long flags;
		s64 real_ns, gap_ps, fine_ps = 0;
		int q_ps, q_use;
		bool q_ok;
		u64 base2;
		int ret, used = 0;
		uint m;

		if (use_pio && !pio && !(tries++ % 10)) {
			int err = pio_setup();

			pr_info(DRV ": PIO setup %s (%d)\n", err ? "failed, polling until retry" : "ok", err);
		}
		m = pio ? READ_ONCE(mode) : 0;

		if (!locked) {
			if (acquire(&edge)) {
				temp_update();
				steer_coast();
				continue;
			}
			acquisitions++;
			prev_edge = 0;
			period = one_s;
			next = edge + period;
			w = ns_to_cyc(acq_window_ns);
			locked = true;
			consec_miss = 0;
			if (pio)
				pio_reset_sm();
		}

		if (m == 2) {
			ktime_t kt;
			u64 tgt = next + ns_to_cyc(late_us * 1000ULL);
			s64 left = (s64)(tgt - cnt());

			if (left > 0) {
				kt = ns_to_ktime(mul_u64_u32_div(left, NSEC_PER_SEC, freq));
				set_current_state(TASK_INTERRUPTIBLE);
				if (!kthread_should_stop())
					schedule_hrtimeout(&kt, HRTIMER_MODE_REL);
				__set_current_state(TASK_RUNNING);
			}
			if (kthread_should_stop())
				break;
			local_irq_save(flags);
			ret = (readl(rio_in) & pin_mask) ? -EAGAIN : -ETIMEDOUT;
		} else {
			sleep_until_cyc(next - w);
			if (kthread_should_stop())
				break;
			while ((s64)(cnt() - (next - w)) < 0)
				cpu_relax();
			local_irq_save(flags);
			ret = poll_window(next + w, &lo, &hi);
		}
		if (m && (!ret || ret == -EAGAIN))
			do_pings(pings);
		if (!ret || ret == -EAGAIN)
			read_phc(phcr);
		local_irq_restore(flags);
		ktime_get_snapshot(&snap);

		if (!ret) {
			/* coarse edge = midpoint of last-low and first-high samples */
			base2 = (lo.c0 + lo.c1 + hi.c0 + hi.c1) / 2;
			gap_ps = half_to_ps((s64)(hi.c0 + hi.c1 - lo.c0 - lo.c1));
			if (m)
				used = evaluate_pings(pings, base2, gap_ps, &fine_ps,
						      &ent.spread_ns, &ent.rtt_ns);
		} else if (m && ret == -EAGAIN) {
			/*
			 * No bracket: the pin was already high. The state machine
			 * still timed the edge; check it against the prediction.
			 */
			base2 = 2 * next;
			gap_ps = 2000LL * max(window_ns, cyc_to_ns(w));
			used = evaluate_pings(pings, base2, gap_ps, &fine_ps,
					      &ent.spread_ns, &ent.rtt_ns);
			if (used) {
				ret = 0;
				if (m == 1)
					late_recovered++;
			}
			gap_ps = 0;
		}

		if (ret) {
			misses++;
			temp_update();
			steer_coast();
			last_miss = ret;
			next += period;
			w = min_t(u64, w * 2, ns_to_cyc(acq_window_ns));
			if (++consec_miss >= 3)
				locked = false;
			if (m)
				pio_reset_sm();
			continue;
		}

		if (debug_pulses) {
			int i;

			debug_pulses--;
			pr_info(DRV ": dbg used=%d fine-coarse=%lld ps gap=%lld ps\n",
				used, fine_ps, gap_ps);
			for (i = 0; m && i < N_PINGS; i++)
				pr_info(DRV ": dbg ping%d t=%lld ns rtt=%u ns x=%08x iters=%u\n", i,
					div_s64(half_to_ps((s64)(pings[i].c0 + pings[i].c1 - base2)), 1000),
					cyc_to_ns(pings[i].c1 - pings[i].c0),
					pings[i].x, ~pings[i].x);
		}

		/* PIO reading rejected: a lost pulse is less harmful than a bad one */
		if (m && !used) {
			skipped++;
			temp_update();
			steer_coast();
			pio_bad++;
			pio_reset_sm();
			next += period;
			if (++consec_miss >= 3)
				locked = false;
			continue;
		}
		if (!used)
			fine_ps = 0;
		real_ns = ktime_to_ns(snap.real) +
			  div_s64(half_to_ps((s64)(base2 - 2 * snap.cycles)) + fine_ps, 1000) +
			  calib_ns;
		q_ok = qerr_get(real_ns, &q_ps);
		q_use = READ_ONCE(qerr_comp) ? q_ps : 0;
		if (q_ok)
			qerr_used++;
		else
			qerr_missing++;
		ev.ts_real = ns_to_timespec64(real_ns + DIV_ROUND_CLOSEST(q_use, 1000));
		pps_event(pps, &ev, PPS_CAPTUREASSERT, NULL);
		pulses++;

		ent.real_ns = real_ns;
		ent.gap_ns = (u32)div_s64(gap_ps, 1000);
		ent.coarse_minus_fine = (s32)div_s64(-fine_ps, 1000);
		ent.used = used;
		/* the log keeps the offset to the raw pulse; steering uses the corrected one */
		ent.phc_off = phc_phase(phcr, base2, fine_ps);
		phc_off_ns = phc_phase(phcr, base2, fine_ps + q_use);
		ent.qerr_ps = q_ok ? q_ps : S32_MIN;
		ent.raw_ps = mul_u64_u32_div(base2, 1000000, (2 * freq) / 1000000) + fine_ps;
		ent.phc_freq = phc_freq_ppb;
		log_pulse(&ent);
		temp_update();
		sim_advance(base2 / 2);
		if (READ_ONCE(coast_test)) {
			steer_coast();
		} else {
			steer(phc_off_ns - (s32)div_s64(sim_target_ps, 1000), base2 / 2);
			last_pulse_jiffies = jiffies;
		}
		sim_apply_step();

		if (m)
			pio_ok++;

		edge = base2 / 2 + div_s64(fine_ps * (freq / 1000000), 1000000);
		if (prev_edge) {
			u64 p = edge - prev_edge;

			if (p > one_s - one_s / 5000 && p < one_s + one_s / 5000)
				period = p;
		}
		prev_edge = edge;
		next = edge + period;
		w = ns_to_cyc(window_ns);
		consec_miss = 0;
	}
	return 0;
}

static int __init pps_rp1_poll_init(void)
{
	struct pps_source_info info = {
		.name	= "pps-rp1-poll",
		.path	= "",
		.mode	= PPS_CAPTUREASSERT | PPS_OFFSETASSERT |
			  PPS_CANWAIT | PPS_TSFMT_TSPEC,
		.owner	= THIS_MODULE,
	};
	int ret;

	if (gpio > 27 || cpu >= nr_cpu_ids || !cpu_online(cpu))
		return -EINVAL;
	pin_mask = BIT(gpio);
	freq = arch_timer_get_cntfrq();
	if (freq < 1000000)
		return -ENODEV;

	rio_in = ioremap(rio_phys + in_off, 4);
	pio_fifo = ioremap(pio_phys, 0x20);
	phc_tn = ioremap(phc_tn_phys, 4);
	logbuf = kvcalloc(LOG_N, sizeof(*logbuf), GFP_KERNEL);
	if (!rio_in || !pio_fifo || !phc_tn || !logbuf) {
		ret = -ENOMEM;
		goto err;
	}

	pps = pps_register_source(&info, PPS_CAPTUREASSERT | PPS_OFFSETASSERT);
	if (IS_ERR(pps)) {
		ret = PTR_ERR(pps);
		goto err;
	}
	thr = kthread_create(capture_thread, NULL, "pps_rp1_poll/%u", cpu);
	if (IS_ERR(thr)) {
		ret = PTR_ERR(thr);
		pps_unregister_source(pps);
		goto err;
	}
	kthread_bind(thr, cpu);
	dbg_dir = debugfs_create_dir(DRV, NULL);
	debugfs_create_file("log", 0400, dbg_dir, NULL, &log_fops);
	wake_up_process(thr);

	pr_info(DRV ": capturing GPIO%u on CPU%u as pps%d\n",
		gpio, cpu, pps->id);
	return 0;
err:
	pio_teardown();
	kvfree(logbuf);
	if (phc_tn)
		iounmap(phc_tn);
	if (pio_fifo)
		iounmap(pio_fifo);
	if (rio_in)
		iounmap(rio_in);
	return ret;
}

static void __exit pps_rp1_poll_exit(void)
{
	kthread_stop(thr);
	debugfs_remove_recursive(dbg_dir);
	pps_unregister_source(pps);
	pio_teardown();
	if (phc_file)
		filp_close(phc_file, NULL);
	iounmap(phc_tn);
	kvfree(logbuf);
	iounmap(pio_fifo);
	iounmap(rio_in);
}

module_init(pps_rp1_poll_init);
module_exit(pps_rp1_poll_exit);
MODULE_DESCRIPTION("Hardware-assisted PPS capture on Raspberry Pi 5 RP1 GPIO");
MODULE_LICENSE("GPL");
