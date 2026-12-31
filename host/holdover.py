#!/usr/bin/env python3
"""Learns how the PHC crystal drifts and tells the kernel module, for the time without GPS.

While GPS is present the module steers the PHC, so the frequency correction it needs is known
every second. This helper records that correction next to what the board can measure without
GPS and fits weights to it. From then on it writes its prediction to the module about once a
second. When the pulses stop, the module applies the change of that prediction.

Measurements, each with a proportional part (its value) and a derivative part (its value minus
its own 10-minute average):
  m     rate of the PHC crystal against the CPU counter crystal, ppb
  cpu   CPU temperature, 40 s average
  pmic  temperature of the power chip
  fan   fan speed

The weights are updated with every sample; older samples fade with a time constant that can be
set (45 minutes by default), and new weights are taken into use every 5 minutes. During a fast CPU
temperature change the fixed temperature model of the module is followed instead, because
the two crystals then heat up at different speeds.
"""
import glob, json, math, os, signal, subprocess, sys, time
from collections import deque
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

P = "/sys/module/pps_rp1_poll/parameters/"
STATE = "/var/lib/ptp-gm/holdover.json"
STATUS = "/run/ptp-gm/holdover.json"
STEP = 10                     # seconds per sample
LAGS = (6, 30, 90)            # samples: changes over 1, 5 and 15 minutes are fitted
WINDOW = 3 * 3600 // STEP     # samples kept
RELEARN = 300                 # seconds between taking new weights into use
MEMORY_MIN = 45               # minutes after which a sample counts for about a third; the setting learn_memory_min replaces it
RIDGE = 0.003
GUARD_C, GUARD_S = 2.0, 300   # CPU 40 s average this far from its 240 s average: fixed model for this long
TC1, TC2 = 5.160, 20.990      # the module's fixed model, ppb per degree (tc1_mppb, tc2_mppb)
NAMES = ("m", "cpu", "pmic", "fan", "d_m", "d_cpu", "d_pmic", "d_fan")
BOUND_S = (10, 30, 60, 120, 300, 600, 1800, 3600)   # durations without GPS for which the largest error is worked out
BOUND_MIN = 100               # start points needed before a figure is given
SAFETY = 2.0                  # the largest error seen is multiplied by this before it is announced


class Lp:
    """First-order low-pass."""
    def __init__(self, tau): self.tau, self.v = tau, None
    def step(self, x, dt):
        self.v = x if self.v is None else self.v + (x - self.v) * dt / (self.tau + dt)
        return self.v


def solve(a, b):
    """Solves a x = b for a small symmetric positive matrix. Returns None if it cannot."""
    n = len(b); m = [row[:] + [b[i]] for i, row in enumerate(a)]
    for i in range(n):
        p = max(range(i, n), key=lambda r: abs(m[r][i]))
        if abs(m[p][i]) < 1e-12: return None
        m[i], m[p] = m[p], m[i]
        for r in range(i + 1, n):
            f = m[r][i] / m[i][i]
            for c in range(i, n + 1): m[r][c] -= f * m[i][c]
    x = [0.0] * n
    for i in reversed(range(n)):
        x[i] = (m[i][n] - sum(m[i][c] * x[c] for c in range(i + 1, n))) / m[i][i]
    return x


class Learner:
    """Weighted least squares that is updated with every sample. It fits the change of the needed
    correction to the change of the features over the spans in LAGS. A sample's weight falls to
    about a third after `memory` seconds."""
    def __init__(self, memory=MEMORY_MIN * 60, ridge=RIDGE):
        k = len(NAMES); self.A = [[0.0] * k for _ in range(k)]; self.B = [0.0] * k; self.n = 0.0
        self.hist = deque(maxlen=max(LAGS)); self.ridge = ridge; self.memory = memory; self.g = math.exp(-STEP / memory)
    def rows(self, s):
        """The changes this sample forms with earlier ones: (feature changes, change of the correction, span)."""
        for L in LAGS:
            if len(self.hist) >= L:
                a = self.hist[-L]
                if a[3] and s[3] and abs(s[0] - a[0] - L * STEP) < STEP / 2: yield [p - q for p, q in zip(s[2], a[2])], s[1] - a[1], L
    def add(self, s):
        """s: (time, needed correction in ppb, features, usable, ...)."""
        k = len(self.B); g = self.g; self.n *= g
        for i in range(k):
            self.B[i] *= g
            for j in range(i, k): self.A[i][j] *= g
        for z, y, _ in self.rows(s):
            self.n += 1
            for i in range(k):
                self.B[i] += z[i] * y
                for j in range(i, k): self.A[i][j] += z[i] * z[j]
        self.hist.append(s)
    def weights(self):
        """None until about one memory length of data has been seen."""
        k = len(self.B); n = self.n
        if n < self.memory / STEP: return None
        sc = [math.sqrt(self.A[i][i] / n) + 1e-9 for i in range(k)]
        M = [[(self.A[i][j] if j >= i else self.A[j][i]) / (sc[i] * sc[j]) + (self.ridge * n if i == j else 0.0) for j in range(k)] for i in range(k)]
        w = solve(M, [self.B[i] / sc[i] for i in range(k)])
        return None if w is None else [w[i] / sc[i] for i in range(k)]


def bounds(samples, col, step=STEP):
    """What a GPS loss would have cost at every moment in the kept samples: the rate is frozen at the
    mean of the last minute and the prediction in column `col` is followed. Returns {seconds: largest
    time error in ns}. Column 4 is what this helper predicted at the time, column 5 the fixed model."""
    c = [0.0]; gap = [0]
    for i, s in enumerate(samples):
        ok = len(s) > col and s[col] is not None
        c.append(c[-1] + ((s[1] - s[col]) * step if ok else 0.0))
        if i: gap.append(gap[-1] + (0 if ok and abs(s[0] - samples[i - 1][0] - step) < step / 2 else 1))
        elif not ok: gap[0] = 1
    out = {}
    for sec in BOUND_S:
        h = sec // step; worst = 0.0; cnt = 0
        for i in range(6, len(samples) - h + 1):
            if gap[i + h - 1] != gap[i - 6] or (i == 6 and gap[0]): continue
            e = abs(c[i + h] - c[i] - h * (c[i] - c[i - 6]) / 6); cnt += 1
            if e > worst: worst = e
        if cnt >= BOUND_MIN: out[sec] = round(worst)
    return out


class Crystal:
    """Rate of the PHC crystal against the CPU counter, with the module's steering taken out."""
    def __init__(self, span=30): self.buf = deque(); self.span = span; self.cum = 0.0; self.last = None
    def reset(self): self.buf.clear(); self.last = None
    def add(self, raw_ns, phc_ns, freq_ppb):
        """One reading: counter time, PHC time, and the correction the module applies now."""
        if self.last:
            dt = (raw_ns - self.last[0]) / 1e9
            if not 0 < dt < 2.5: self.reset()
            else:
                since = min(dt, (phc_ns % 10**9) / 1e9)      # the module changes its correction at the PHC second
                self.cum += self.last[2] * (dt - since) + freq_ppb * since
        self.last = (raw_ns, phc_ns, freq_ppb)
        if not self.buf: self.t0, self.p0, self.cum = raw_ns, phc_ns, 0.0
        self.buf.append(((raw_ns - self.t0) / 1e9, (phc_ns - self.p0) - (raw_ns - self.t0) - self.cum))
        while self.buf[-1][0] - self.buf[0][0] > self.span: self.buf.popleft()
    def rate(self):
        """ppb, or None while there are too few readings."""
        n = len(self.buf)
        if n < 8 or self.buf[-1][0] - self.buf[0][0] < self.span * 0.6: return None
        mx = sum(x for x, _ in self.buf) / n; my = sum(y for _, y in self.buf) / n
        sxx = sum((x - mx) ** 2 for x, _ in self.buf)
        return sum((x - mx) * (y - my) for x, y in self.buf) / sxx


class Model:
    """Features, learning and the prediction. Fed once a second; knows nothing about the hardware."""
    def __init__(self):
        self.cpu40, self.cpu240, self.pmic, self.fan = Lp(40), Lp(240), Lp(120), Lp(60)
        self.slow = [Lp(600) for _ in range(4)]
        self.samples = deque(maxlen=WINDOW); self.w = None; self.rows = 0; self.resid = None; self.learner = Learner(); self.e2 = None
        self.out = 0.0; self.prev = None; self.guard_until = 0; self.learned_at = 0; self.block = []
        self.x = None; self.bound = {}
    def second(self, t, cpu, pmic, fan):
        c40 = self.cpu40.step(cpu, 1); c240 = self.cpu240.step(cpu, 1); self.pmic.step(pmic, 1); self.fan.step(fan, 1)
        if abs(c40 - c240) > GUARD_C: self.guard_until = t + GUARD_S
    def sample(self, t, m, need):
        """Every STEP seconds. m: crystal rate, need: correction measured with GPS, or None without."""
        p = [m, self.cpu40.v, self.pmic.v, self.fan.v]
        x = p + [p[j] - self.slow[j].step(p[j], STEP) for j in range(4)]
        guard = t < self.guard_until
        fixed = TC1 * self.cpu40.v + TC2 * self.cpu240.v
        if self.prev is not None and t - self.prev[0] < 3 * STEP:
            if guard or self.w is None: self.out += fixed - self.prev[2]
            else: self.out += sum(w * (a - b) for w, a, b in zip(self.w, x, self.prev[1]))
        self.prev = (t, x, fixed); self.x = x
        if need is not None:
            s = (t, need, x, not guard, self.out, fixed); self.samples.append(s)
            if self.w is not None:                                  # how far the weights in use were off, before this sample teaches them
                for z, y, L in self.learner.rows(s):
                    if L == 30:
                        e = y - sum(w * v for w, v in zip(self.w, z)); self.e2 = e * e if self.e2 is None else self.e2 + (e * e - self.e2) / 60
                        self.resid = math.sqrt(self.e2)
            self.learner.add(s); self.rows = round(self.learner.n)
            if t - self.learned_at >= RELEARN:
                w = self.learner.weights()
                self.learned_at = t if w else t - RELEARN + 60       # not enough data yet: try again in a minute
                if w: self.w = w
                self.rebound()
        return self.out
    def set_memory(self, minutes):
        """Changes how fast old samples fade. The kept samples are learned again with the new setting."""
        sec = max(300, int(minutes * 60))
        if sec == self.learner.memory: return False
        self.learner = Learner(sec)
        for s in self.samples: self.learner.add(s)
        self.rows = round(self.learner.n); w = self.learner.weights()
        if w: self.w = w
        return True
    def rebound(self):
        s = list(self.samples)
        self.bound = {"learned": {k: round(v * SAFETY) for k, v in bounds(s, 4).items()}, "fixed": {k: round(v * SAFETY) for k, v in bounds(s, 5).items()}}
    def ready(self): return self.w is not None
    def dump(self): return {"samples": [list(s) for s in self.samples], "w": self.w, "resid": self.resid, "rows": self.rows, "out": self.out}
    def load(self, d, now):
        for s in d.get("samples", []):
            if now - s[0] < WINDOW * STEP and len(s[2]) == len(NAMES): self.samples.append((s[0], s[1], s[2], bool(s[3])) + tuple(s[4:6]))
        if self.samples and now - self.samples[-1][0] < 120 and isinstance(d.get("out"), (int, float)): self.out = float(d["out"])   # no jump in what the module is told
        self.rebound()
        self.learner = Learner(self.learner.memory)
        for s in self.samples: self.learner.add(s)
        self.rows = round(self.learner.n); w = self.learner.weights()
        if w and now - self.samples[-1][0] < 3600: self.w = w
        elif d.get("w") and len(d["w"]) == len(NAMES) and self.samples and now - self.samples[-1][0] < 3600:
            self.w, self.resid = d["w"], d.get("resid")


class Need:
    """The correction the crystal needs, from what the module reports after each pulse."""
    def __init__(self): self.rows = []
    def add(self, pulses, off_ns, freq_ppb, locked):
        if not locked or (self.rows and pulses != self.rows[-1][0] + 1): self.rows = []
        if locked: self.rows.append((pulses, off_ns, freq_ppb))
    def take(self):
        """After STEP+1 pulses in a row: mean correction applied minus the drift that was left."""
        if len(self.rows) < STEP + 1: return None
        r = self.rows[-(STEP + 1):]; self.rows = self.rows[-1:]
        if max(abs(b[1] - a[1]) for a, b in zip(r, r[1:])) > 2000: return None
        return sum(x[2] for x in r[:-1]) / STEP - (r[-1][1] - r[0][1]) / STEP


# ---- hardware ----
def rd(path, default=None):
    try: return open(path).read().strip()
    except OSError: return default
def hwmon(name):
    for p in glob.glob("/sys/class/hwmon/hwmon*"):
        if rd(p + "/name") == name: return p
def pmic_temp():
    try:
        o = subprocess.run(["vcgencmd", "measure_temp", "pmic"], capture_output=True, text=True, timeout=3).stdout
        return float(o.split("=")[1].split("'")[0])
    except (OSError, subprocess.SubprocessError, IndexError, ValueError): return None
def phc_pair(clk, tries=5):
    """PHC time and counter time of the same moment: the reading with the shortest bracket."""
    best = None
    for _ in range(tries):
        a = time.clock_gettime_ns(time.CLOCK_MONOTONIC_RAW); p = time.clock_gettime_ns(clk); b = time.clock_gettime_ns(time.CLOCK_MONOTONIC_RAW)
        if best is None or b - a < best[2]: best = ((a + b) // 2, p, b - a)
    return best
def write_atomic(path, text):
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path + ".tmp", "w") as f: f.write(text)
        os.replace(path + ".tmp", path)
    except OSError as e: print("cannot write %s: %s" % (path, e), flush=True)


def main():
    dry = "--dry" in sys.argv
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    state, status = (sys.argv[sys.argv.index("--dir") + 1] + "/state.json", sys.argv[sys.argv.index("--dir") + 1] + "/status.json") if "--dir" in sys.argv else (STATE, STATUS)
    fd = os.open(rd(P + "phc_dev", "/dev/ptp0"), os.O_RDONLY); clk = (~fd << 3) | 3
    fanp = hwmon("pwmfan"); model = Model(); cry = Crystal(); need = Need()
    cfg_at = [None]
    def memory():
        """The setting learn_memory_min, read again when the settings file changes."""
        try:
            import gmconfig
            m = os.stat(gmconfig.PATH).st_mtime_ns
            if m != cfg_at[0]:
                cfg_at[0] = m
                if model.set_memory(gmconfig.load()["clock"]["learn_memory_min"]): print("memory of the model: %d min, %d rows" % (model.learner.memory // 60, model.rows), flush=True)
        except (OSError, ValueError, KeyError, ImportError): pass
    memory()
    try: model.load(json.load(open(state)), time.time())
    except (OSError, ValueError, KeyError, TypeError): pass
    can_write = not dry and os.path.exists(P + "ext_mppb")
    print("learned drift model: %d samples kept, %s" % (len(model.samples), "writing to the module" if can_write else "not writing: " + ("test run" if dry else "this module version has no input for it")), flush=True)
    pmic = None; n = 0; steps = rd(P + "phc_steps"); saved = time.time(); mnoise = deque(maxlen=60); out = model.out      # carried over a restart, so the module sees no jump
    while True:
        try:
            time.sleep((1.5 - time.time() % 1) % 1 or 1)       # half a second after each pulse
            t = time.time()
            if n % 5 == 0: pmic = pmic_temp() or pmic
            if pmic is None and n < 30: n += 1; continue          # no power chip sensor: go on without it after 30 s
            cpu = int(rd("/sys/class/thermal/thermal_zone0/temp", "0")) / 1000; fan = float(rd(fanp + "/fan1_input", "0")) if fanp else 0.0
            freq = int(rd(P + "phc_freq_ppb", "0")); age = int(rd(P + "pulse_age_s", "-1")); pulses = int(rd(P + "pulses", "0")); off = int(rd(P + "phc_off_ns", "0"))
            locked = 0 <= age <= 1 and rd(P + "coast_test") != "Y" and rd(P + "steer_phc") == "Y" and abs(off) < 500
            s = rd(P + "phc_steps")
            if s != steps: steps = s; cry.reset()
            raw, phc, _ = phc_pair(clk); cry.add(raw, phc, freq)
            need.add(pulses, off, freq, locked); model.second(t, cpu, pmic or 0.0, fan)
            n += 1
            if n % STEP == 0:
                m = cry.rate(); memory()
                if m is not None:
                    nd = need.take(); mnoise.append(m); out = model.sample(t, m, nd)
                    st = "off" if rd(P + "ext_comp") == "N" else "waiting for data" if not model.ready() else "GPS lost" if not locked else "load peak" if t < model.guard_until else "ready"
                    write_atomic(status, json.dumps({"t": t, "state": st, "writing": can_write, "samples": len(model.samples), "rows": model.rows, "memory_min": model.learner.memory // 60,
                        "weights": dict(zip(NAMES, model.w)) if model.w else None, "residual_ppb": model.resid, "learned": model.learned_at, "out_ppb": round(out, 2), "m_ppb": round(m, 2), "need_ppb": nd, "bound_ns": model.bound}))
                if t - saved > 1800 and (not dry or "--dir" in sys.argv): saved = t; write_atomic(state, json.dumps(model.dump()))
            if can_write and model.ready():
                with open(P + "ext_mppb", "w") as f: f.write("%d" % round(out * 1000))
        except (OSError, ValueError) as e: print("holdover:", e, flush=True); time.sleep(5)
        except SystemExit:
            if not dry or "--dir" in sys.argv: write_atomic(state, json.dumps(model.dump()))      # keep what was learned across a restart
            raise


if __name__ == "__main__": main()
