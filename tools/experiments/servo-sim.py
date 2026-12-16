#!/usr/bin/python3 -I
"""Replay recorded GPS edges (free-running CPU counter) through servos and temperature models."""
import statistics as st,math
P={}
for l in open('/sys/kernel/debug/pps_rp1_poll/log'):
    if l[0]!='#':
        f=list(map(int,l.split()))
        if f[5]: P[round(f[0]/1e9)]=f[6]
T={}
for l in open('/var/lib/ptp-gm/results/temp.log'):
    f=l.split()
    if len(f)==4: T[int(f[0])]=(int(f[1])/1000,int(f[2])/1000)
k0=min(P); X={k:(v-P[k0])/1000-(k-k0)*1e9 for k,v in P.items()}   # phase error ns
ks=sorted(X); seg=[k for k in ks if k>=ks[0]+400]
def q(v): v=sorted(map(abs,v)); return f'rms {(sum(x*x for x in v)/len(v))**.5:7.1f}  p99 {v[len(v)*99//100]:7.1f}  max {v[-1]:7.1f} ns'
print('Alpha-beta servo, prediction error at each new pulse (includes ~6 ns pulse noise):')
for step in (1,4,16):
  for a in (.2,.4,.7,1.0):
    b=a*a/(2-a); ph=X[seg[0]]; fr=(X[seg[60]]-X[seg[0]])/(seg[60]-seg[0]); last=seg[0]; e=[]
    for k in seg[1:]:
        dt=k-last
        if dt<step: continue
        pr=ph+fr*dt; r=X[k]-pr; ph=pr+a*r; fr+=b*r/dt; last=k
        if k>seg[0]+200: e.append(r)
    print(f'  update every {step:2d}s gain {a}: {q(e)}')
def solve(A,y):
    n=len(A[0]); M=[[sum(r[i]*r[j] for r in A) for j in range(n)]+[sum(r[i]*v for r,v in zip(A,y))] for i in range(n)]
    for i in range(n):
        p=max(range(i,n),key=lambda z:abs(M[z][i])); M[i],M[p]=M[p],M[i]
        for z in range(n):
            if z!=i: f=M[z][i]/M[i][i]; M[z]=[u-f*w for u,w in zip(M[z],M[i])]
    return [M[i][n]/M[i][i] for i in range(n)]
tk=sorted(k for k in T if k in X); 
def lp(tau,j):
    o={};s=T[tk[0]][j];p=tk[0]
    for k in tk: s+=(T[k][j]-s)*(1-math.exp(-(k-p)/tau)); p=k; o[k]=s
    return o
F={k:(X[k+10]-X[k])/10 for k in tk if k+10 in X}
best=None
for tau in (5,15,30,60,120,240):
    L=lp(tau,0); K=[k for k in F if k>tk[0]+60]
    A=[[1,L[k]-65,(L[k]-65)**2,T[k][0]-65,T[k][1]-59] for k in K]; y=[F[k] for k in K]; c=solve(A,y)
    res=[v-sum(p*q_ for p,q_ in zip(c,r)) for r,v in zip(A,y)]
    if best is None or st.pstdev(res)<best[0]: best=(st.pstdev(res),tau,dict(zip(K,[sum(p*q_ for p,q_ in zip(c,r)) for r in A])),st.pstdev(y))
print(f'Temperature model (in-sample, {len(best[2])} s of data): frequency spread {best[3]:.0f} -> {best[0]:.0f} ppb, lag {best[1]} s')
M=best[2]
for H in (1,16,60):
    n=[];t=[]
    for k in M:
        if all(z in X for z in (k-30,k+H)) and k-25 in M and k+H in M:
            f0=(X[k]-X[k-30])/30; n.append(X[k+H]-X[k]-f0*H)
            back=[M[z] for z in range(k-30,k) if z in M]; fw=[M[z] for z in range(k,k+H) if z in M]
            if back and fw: t.append(X[k+H]-X[k]-(f0+st.mean(fw)-st.mean(back))*H)
    print(f'  coasting {H:2d}s without GPS: plain {q(n)} | with temp model {q(t)}')
