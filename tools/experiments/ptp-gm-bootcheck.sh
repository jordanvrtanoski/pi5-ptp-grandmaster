#!/bin/bash
mkdir -p /var/lib/ptp-gm/results
# One-shot post-reboot check of the GPS PTP grandmaster: settle 5 min, measure 10 min.
OUT=/var/lib/ptp-gm/results/ptp-gm-bootcheck.txt
SETTLE=300; MEAS=600
{
echo "### Boot check started $(date -u +%FT%TZ), uptime $(cut -d' ' -f1 /proc/uptime)s"
echo "--- kernel cmdline console:"; grep -o 'console=[^ ]*' /proc/cmdline
echo "--- devices:"; ls -l /dev/gps-pps /dev/ttyAMA0 2>&1
for p in /sys/class/pps/pps*; do echo "$p: $(cat $p/name)"; done
echo "--- services:"; for s in chrony gpsd ptp4l-gm phc2sys-gm eth0-coalesce serial-getty@ttyAMA0; do echo "$s: $(systemctl is-active $s)"; done
echo "--- coalescing:"; ethtool -c eth0 | grep -E '^(rx|tx)-usecs:'
} > $OUT 2>&1
sleep $SETTLE
START=$(date -u +'%F %T'); START_EPOCH=$(date +%s)
echo "### Measurement window: $START UTC + ${MEAS}s" >> $OUT
sleep $MEAS
{
echo "--- chronyc sources:"; chronyc sources
echo "--- chronyc tracking:"; chronyc tracking
echo "--- PTP time properties:"; pmc -u -b 0 'GET TIME_PROPERTIES_DATA_SET' | grep -E 'currentUtcOffset|ptpTimescale|Traceable|timeSource'
echo "--- ptp4l port state:"; pmc -u -b 0 'GET PORT_DATA_SET' | grep portState
echo "--- PPS raw offsets during window (chrony refclocks.log):"
awk -v s="$START" '$3=="PPS" && ($1" "substr($2,1,8))>=s {print $8}' /var/log/chrony/refclocks.log | python3 -I -c '
import sys,statistics as st
v=sorted(float(x)*1e9 for x in sys.stdin.read().split()); n=len(v)
if n<10: print("too few samples:",n); sys.exit()
print(f"n={n} mean={st.mean(v):.0f}ns stdev={st.pstdev(v):.0f}ns p1={v[n//100]:.0f} p50={v[n//2]:.0f} p99={v[n*99//100]:.0f} min={v[0]:.0f} max={v[-1]:.0f}")
d=[abs(a-b) for a,b in zip(v,v[1:])]'
echo "--- chrony system clock offset during window (tracking.log, ns):"
awk -v s="$START" '$3=="PPS" && ($1" "$2)>=s {print $7}' /var/log/chrony/tracking.log | python3 -I -c '
import sys,statistics as st
v=sorted(float(x)*1e9 for x in sys.stdin.read().split()); n=len(v)
if n<3: print("too few samples:",n); sys.exit()
print(f"n={n} mean={st.mean(v):.0f}ns stdev={st.pstdev(v):.0f}ns min={v[0]:.0f} max={v[-1]:.0f}")'
echo "--- phc2sys system->PHC offsets during window (ns):"
journalctl -u phc2sys-gm --since "@$START_EPOCH" --no-pager -o cat | grep -oP "sys offset\s+\K-?\d+" | python3 -I -c '
import sys,statistics as st
v=sorted(int(x) for x in sys.stdin.read().split()); n=len(v)
if n<10: print("too few samples:",n); sys.exit()
print(f"n={n} mean={st.mean(v):.0f}ns stdev={st.pstdev(v):.0f}ns p1={v[n//100]} p50={v[n//2]} p99={v[n*99//100]} min={v[0]} max={v[-1]}")'
echo "--- errors since boot:"; journalctl -b -p err -u chrony -u gpsd -u ptp4l-gm -u phc2sys-gm --no-pager -o cat | sort | uniq -c | sort -rn | head
echo "--- AppArmor denials since boot:"; dmesg | grep DENIED | grep -E 'gpsd|ptp4l|phc2sys|chrony' | tail -5
echo "### Done $(date -u +%FT%TZ)"
} >> $OUT 2>&1
systemctl disable ptp-gm-bootcheck.service
