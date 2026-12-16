#!/usr/bin/python3 -I
"""Frequency of the CPU crystal and of the PHC (RP1) crystal against GPS, versus temperature."""
import subprocess,re,statistics as st
T={}
for l in open('/var/lib/ptp-gm/results/temp.log'):
    f=l.split()
    if len(f)==4: T[int(f[0])]=(int(f[1])/1000,int(f[2])/1000)
P={}
for l in open('/sys/kernel/debug/pps_rp1_poll/log'):
    if l[0]!='#':
        f=list(map(int,l.split()))
        if f[5]: P[round(f[0]/1e9)]=f
ks=sorted(P); a,b=ks[0],ks[-1]
o=subprocess.run(['journalctl','-u','phc2sys-gm','--since',f'@{a}','-o','short-unix','--no-pager'],capture_output=True,text=True).stdout
A={}
for l in o.splitlines():
    m=re.match(r'(\d+)\.\d+ .*: phc2sys\[.*freq\s+([-+]\d+)',l)
    if m: A.setdefault(int(m[1]),[]).append(int(m[2]))
W=30; R=[]
for s in range(a,b-W,W):
    e=s+W
    if s not in P or e not in P: continue
    cpu=((P[e][6]-P[s][6])/1000-W*1e9)/W                 # ppb, counter vs GPS
    sysr=((P[e][0]-P[s][0])-W*10**9)/W                   # ppb, system clock vs GPS
    adj=[x for k in range(s,e) for x in A.get(k,[])]
    t=[T[k] for k in range(s,e) if k in T]
    if not adj: continue
    phc=sysr-st.mean(adj)
    R.append((s,cpu,phc,sysr,*( (st.mean(x[0] for x in t),st.mean(x[1] for x in t)) if len(t)>20 else (None,None))))
print('time(UTC)  cpu_xtal  phc_xtal  sysclk_rate [ppb vs GPS]  Tcpu  Trp1')
import time
for r in R[::2]: print(time.strftime('%H:%M:%S',time.gmtime(r[0])),f'{r[1]:9.1f} {r[2]:9.1f} {r[3]:8.1f}   ',*(f'{x:5.1f}' if x else '  -  ' for x in r[4:]))
print('range over log: CPU crystal %.0f ppb, PHC crystal %.0f ppb'%(max(r[1] for r in R)-min(r[1] for r in R),max(r[2] for r in R)-min(r[2] for r in R)))
def fit(x,y):
    mx,my=st.mean(x),st.mean(y); sxx=sum((u-mx)**2 for u in x); k=sum((u-mx)*(v-my) for u,v in zip(x,y))/sxx
    return k,st.pstdev([v-my-k*(u-mx) for u,v in zip(x,y)]),st.pstdev(y)
Q=[r for r in R if r[4]]
for n,i in(('CPU crystal',1),('PHC crystal',2)):
    for tn,j in(('Tcpu',4),('Trp1',5)):
        k,res,raw=fit([r[j] for r in Q],[r[i] for r in Q]); print(f'{n} vs {tn}: {k:7.1f} ppb/C, spread {raw:.0f} -> {res:.0f} ppb after linear fit (n={len(Q)})')
