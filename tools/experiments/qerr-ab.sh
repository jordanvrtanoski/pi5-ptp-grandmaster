#!/bin/bash
mkdir -p /var/lib/ptp-gm/results
# Alternate the receiver pulse correction on/off and compare the PHC against the corrected pulse.
P=/sys/module/pps_rp1_poll/parameters; trap 'echo 1 > $P/qerr_comp' EXIT
B=/var/lib/ptp-gm/results/qerr-blocks; : > $B
python3 -I /opt/ptp-gm-web/tools/ubx-utc-log.py 1430 > /var/lib/ptp-gm/results/ubx-utc-after.txt &
for n in 1 2 3; do for c in 1 0; do echo $c > $P/qerr_comp; a=$(date +%s); sleep 240; echo "$c $((a+30)) $(date +%s)" >> $B; done; done
wait; cp /sys/kernel/debug/pps_rp1_poll/log /var/lib/ptp-gm/results/qerr.log
python3 -I - > /var/lib/ptp-gm/results/qerr-ab.txt <<'P'
import statistics as st
L={}
for l in open('/var/lib/ptp-gm/results/qerr.log'):
    if l[0]!='#':
        x=l.split()
        if int(x[9])>-10**6: L[round(int(x[0])/1e9)]=(int(x[6])/1e3,int(x[7]),int(x[9])/1e3)
T={0:[],1:[]}
def rep(n,e):
    a=sorted(map(abs,e)); print('%-22s n=%d mean %+.2f stdev %.2f p99 %.1f max %.1f ns'%(n,len(e),st.mean(e),st.pstdev(e),a[int(.99*len(a))],a[-1]))
for l in open('/var/lib/ptp-gm/results/qerr-blocks'):
    c,a,b=map(int,l.split()); e=[L[t][1]+L[t][2] for t in range(a,b) if t in L]; T[c]+=e; rep('block correction=%d'%c,e)
for c in (0,1): rep('ALL correction=%d'%c,T[c])
for g in (0,1):
    r=[]
    for t in L:
        if t-1 in L and t+1 in L: v=[L[k][0]+g*L[k][2] for k in (t-1,t,t+1)]; r.append(v[0]-2*v[1]+v[2])
    print('pulse jitter, correction=%d: %.2f ns (n=%d)'%(g,st.pstdev(r)/6**.5,len(r)))
P
echo Done >> /var/lib/ptp-gm/results/qerr-ab.txt
