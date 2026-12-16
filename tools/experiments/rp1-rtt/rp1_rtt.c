// SPDX-License-Identifier: GPL-2.0
/* Read-only: round-trip time of single reads from RP1, in counter ticks. Loads, prints, refuses to stay. */
#include <linux/module.h>
#include <linux/io.h>
#include <linux/sort.h>
#include <linux/delay.h>
#include <linux/timekeeping.h>
#include <clocksource/arm_arch_timer.h>
#include <asm/arch_timer.h>
#define N 24
#define R 40
static u32 d[N * R];
static int cmp(const void *a, const void *b) { return *(u32 *)a < *(u32 *)b ? -1 : *(u32 *)a > *(u32 *)b; }
static void run(const char *n, unsigned long phys)
{
	void __iomem *p = ioremap(phys, 4);
	u32 f = arch_timer_get_cntfrq();
	unsigned long fl;
	int i, r;

	if (!p)
		return;
	for (r = 0; r < R; r++) {
		struct timespec64 t;

		ktime_get_real_ts64(&t);	/* keep away from the GPS pulse */
		if (t.tv_nsec < 100000000 || t.tv_nsec > 900000000)
			msleep(250);
		local_irq_save(fl);
		for (i = 0; i < N; i++) {
			u64 c0 = arch_timer_read_counter();

			readl(p);
			d[r * N + i] = arch_timer_read_counter() - c0;
		}
		local_irq_restore(fl);
		msleep(20);
	}
	iounmap(p);
	sort(d, N * R, sizeof(u32), cmp, NULL);
	pr_info("rp1_rtt: %s min %u p10 %u median %u p90 %u ns\n", n, d[0] * 1000 / (f / 1000000), d[N * R / 10] * 1000 / (f / 1000000),
		d[N * R / 2] * 1000 / (f / 1000000), d[N * R * 9 / 10] * 1000 / (f / 1000000));
}
static int __init i(void)
{
	run("GPIO input", 0x1f000e0008UL);
	run("Ethernet clock", 0x1f001001d4UL);
	run("GPIO input", 0x1f000e0008UL);
	run("Ethernet clock", 0x1f001001d4UL);
	return -EAGAIN;
}
module_init(i);
MODULE_DESCRIPTION("RP1 read round-trip test");
MODULE_LICENSE("GPL");
