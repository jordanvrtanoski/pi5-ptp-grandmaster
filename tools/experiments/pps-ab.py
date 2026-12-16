#!/usr/bin/python3 -I
"""A/B analysis of chrony refclock logs: pps-ab.py 'YYYY-MM-DD HH:MM:SS' [seconds] [refidA refidB]"""
import sys, statistics as st, datetime as dt
start = sys.argv[1]; dur = int(sys.argv[2]) if len(sys.argv) > 2 else 600
A, B = (sys.argv[3], sys.argv[4]) if len(sys.argv) > 4 else ("PPS", "PPSP")
end = (dt.datetime.fromisoformat(start) + dt.timedelta(seconds=dur)).strftime('%F %T')
raw = {A: {}, B: {}}
for line in open('/var/log/chrony/refclocks.log'):
    f = line.split()
    if len(f) < 8 or f[2] not in raw or not f[3].isdigit(): continue
    ts = f[0] + ' ' + f[1][:8]
    if not (start <= ts < end): continue
    sec = round(dt.datetime.fromisoformat(f[0] + ' ' + f[1]).timestamp())
    raw[f[2]][sec] = float(f[6]) * 1e9
def stats(name, v):
    s = sorted(v); n = len(s)
    if n < 10: print(f"{name}: too few samples ({n})"); return
    print(f"{name:34s} n={n:4d} stdev={st.pstdev(v):6.0f}  p1={s[n//100]:7.0f}  p99={s[n*99//100]:7.0f}  min={s[0]:7.0f}  max={s[-1]:7.0f} ns")
def jitter(name, d):
    secs = sorted(d); diffs = [d[b] - d[a] for a, b in zip(secs, secs[1:]) if b - a == 1]
    if len(diffs) < 10: return
    ad = sorted(abs(x) for x in diffs)
    print(f"{name:34s} pulse jitter stdev(diff)/sqrt2={st.pstdev(diffs)/2**.5:6.0f} ns   |diff| p99={ad[len(ad)*99//100]:6.0f}  max={ad[-1]:6.0f} ns")
print(f"window {start} UTC + {dur}s")
for k in (A, B):
    stats(f"{k} raw offset", list(raw[k].values())); jitter(k, raw[k])
common = sorted(set(raw[A]) & set(raw[B]))
stats(f"{A} - {B} same pulse (IRQ delay)", [raw[A][s] - raw[B][s] for s in common])
