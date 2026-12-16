#!/usr/bin/python3 -I
"""Fit the PHC (RP1) crystal's frequency to temperature on heat cycle 1, validate GPS-loss coasting on cycle 2."""
import math,statistics as st
D='/var/lib/ptp-gm/results/'
T={}
for l in open(D+'temp.log'):
    f=l.split()
    if len(f)==4: T[int(f[0])]=(int(f[1])/1000,int(f[2])/1000)
R={}
for l in open(D+'cycles.log'):
    if l[0]!='#':
        f=list(map(int,l.split())); R[round(f[0]/1e9)]=(f[7],f[8])
a=int(open(D+'cycles.start').read()); cut=a+120+150+180; b=int(open(D+'cycles.end').read())
ks=[k for k in sorted(R) if a-40<=k<b]
# free-running phase: remove the applied corrections from the measured offset
F={ks[0]:0.0}; 
for p,k in zip(ks,ks[1:]):
    F[k]=F[p]+(R[k][0]-R[p][0])-R[k][1]*(k-p)
def solve(A,y):
    n=len(A[0]); M=[[sum(r[i]*r[j] for r in A)+(1e-9 if i==j else 0) for j in range(n)]+[sum(r[i]*v for r,v in zip(A,y))] for i in range(n)]
    for i in range(n):
        p=max(range(i,n),key=lambda z:abs(M[z][i])); M[i],M[p]=M[p],M[i]
        for z in range(n):
            if z!=i: f=M[z][i]/M[i][i]; M[z]=[u-f*w for u,w in zip(M[z],M[i])]
    return [M[i][n]/M[i][i] for i in range(n)]
tk=[k for k in range(min(ks),max(ks)+1) if k in T]
def lp(tau,j):
    o={};s=T[tk[0]][j];p=tk[0]
    for k in tk: s+=(T[k][j]-s)*(1-math.exp(-(k-p)/tau)); p=k;o[k]=s
    return o
W=8; Y={k:(F[k+W]-F[k-W])/(2*W) for k in ks if k-W in F and k+W in F and k in T}
tr=[k for k in Y if k<cut]; va=[k for k in Y if k>=cut]
print(f'PHC crystal frequency range: cycle 1 {max(Y[k] for k in tr)-min(Y[k] for k in tr):.0f} ppb, cycle 2 {max(Y[k] for k in va)-min(Y[k] for k in va):.0f} ppb; CPU {min(T[k][0] for k in Y):.0f}-{max(T[k][0] for k in Y):.0f} C, RP1 {min(T[k][1] for k in Y):.0f}-{max(T[k][1] for k in Y):.0f} C')
def q(v): v=sorted(map(abs,v)); return f'rms {(sum(x*x for x in v)/len(v))**.5:6.0f} p95 {v[len(v)*95//100]:6.0f} max {v[-1]:6.0f}'
best=None
for name,taus in (('CPU lag',[(t,) for t in (10,20,40,80,160)]),('CPU two lags',[(t,u) for t in (5,10,20,40) for u in (60,120,240)])):
  for ta in taus:
    Ls=[lp(t,0) for t in ta]; m=[st.mean(L[k] for k in tr) for L in Ls]
    row=lambda k:[1]+[L[k]-mm for L,mm in zip(Ls,m)]
    c=solve([row(k) for k in tr],[Y[k] for k in tr]); M={k:sum(x*y for x,y in zip(c,row(k))) for k in tk}
    rt=st.pstdev(Y[k]-M[k] for k in tr); rv=st.pstdev(Y[k]-M[k] for k in va)
    if best is None or rt<best[0]: best=(rt,rv,name,ta,c,M)
rt,rv,name,ta,c,M=best
print(f'best on cycle 1: {name} tau={ta} coef={[round(x,2) for x in c]}  residual cycle 1 {st.pstdev(Y[k] for k in tr):.0f}->{rt:.0f} ppb, cycle 2 (unseen) {st.pstdev(Y[k] for k in va):.0f}->{rv:.0f} ppb')
for H in (10,30,60,120):
    n=[];t=[]
    for k in va:
        if k-30 in F and k+H in F and all(z in M for z in (k-30,k+H)):
            f0=(F[k]-F[k-30])/30
            mb=st.mean(M[z] for z in range(k-30,k) if z in M); mf=st.mean(M[z] for z in range(k,k+H) if z in M)
            e=F[k+H]-F[k]-f0*H; n.append(e); t.append(e-(mf-mb)*H)
    if n: print(f'  GPS loss {H:3d} s (cycle 2): plain {q(n)} ns | temp model {q(t)} ns')
