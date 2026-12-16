#!/usr/bin/python3 -I
"""pps-metrics.py START_EPOCH END_EPOCH IRQFILE : jitter per capture method, independent of chrony steering"""
import sys,statistics as st,subprocess,re,datetime as dt
a,b=int(sys.argv[1]),int(sys.argv[2])
rows=[list(map(int,l.split())) for l in open('/sys/kernel/debug/pps_rp1_poll/log') if l[0]!='#']
rows=[r for r in rows if a*10**9<=r[0]<b*10**9]
def jit(d):   # {sec: ns} on the free-running counter -> per-pulse jitter from 2nd differences
    d2=[d[k+2]-2*d[k+1]+d[k] for k in d if k+1 in d and k+2 in d]
    if len(d2)<10: return 'too few'
    s=sorted(map(abs,d2)); return f'{st.pstdev(d2)/6**.5:7.1f} ns  (|2nd diff| p99={s[len(s)*99//100]:.0f} max={s[-1]:.0f})'
sec=lambda ns: round(ns/1e9)
f={sec(r[0]):r for r in rows}
print(f'  pulses {len(f)}/{b-a}, PIO used {sum(r[5]>0 for r in rows)}, ping spread max {max((r[3] for r in rows),default=0)} ns')
print('  module edge jitter :',jit({k:r[6]/1000 for k,r in f.items()}))
br=[r for r in rows if r[1] and r[5]]
if br: print('  polling-only (same pulses):',jit({sec(r[0]):r[6]/1000+r[2] for r in br}))
irq={}
for l in open(sys.argv[3]):
    m=re.match(r'(\d+)\.(\d+)#',l)
    if m: t=int(m[1])*10**9+int(m[2]); irq[sec(t)]=t
d=sorted(irq[k]-f[k][0] for k in irq if k in f)
if len(d)>10: print(f'  IRQ minus module   : median {st.median(d):.0f} ns stdev {st.pstdev(d):.0f} p1 {d[len(d)//100]} p99 {d[len(d)*99//100]} max {d[-1]}')
u=lambda e: dt.datetime.fromtimestamp(e,dt.timezone.utc).strftime('%F %T')
tr=[float(x[6])*1e9 for x in map(str.split,open('/var/log/chrony/tracking.log')) if len(x)>7 and x[2]=='PPSP' and u(a)<=x[0]+' '+x[1]<u(b)]
if len(tr)>2: print(f'  system clock offset: n={len(tr)} mean {st.mean(tr):.0f} stdev {st.pstdev(tr):.0f} max|x| {max(map(abs,tr)):.0f} ns')
o=subprocess.run(['journalctl','-u','phc2sys-gm','--since',f'@{a}','--until',f'@{b}','-o','cat','--no-pager'],capture_output=True,text=True).stdout
p=sorted(abs(int(x)) for x in re.findall(r'sys offset\s+(-?\d+)',o))
if p: print(f'  system->PHC        : rms {(sum(x*x for x in p)/len(p))**.5:.0f} p99 {p[len(p)*99//100]} max {p[-1]} ns')
