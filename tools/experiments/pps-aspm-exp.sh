#!/bin/bash
mkdir -p /var/lib/ptp-gm/results
# Cumulative PPS jitter experiment. Runtime changes only; restored at the end.
OUT=/var/lib/ptp-gm/results/pps-jitter-experiments.txt; SETTLE=60; MEAS=300
irq(){ awk -v n="$1" '$0 ~ n {sub(":","",$1); print $1; exit}' /proc/interrupts; }
IP=$(irq "pps@|pps-gpio|pps-rp1"); IU=$(irq "uart-pl011|ttyAMA0"); IE=$(irq "eth0")
[ -n "$IP" ] && [ -n "$IU" ] && [ -n "$IE" ] || { echo "interrupts not found"; exit 1; }
gov(){ for c in /sys/devices/system/cpu/cpu[0-3]/cpufreq/scaling_governor; do echo $1 > $c; done; }
aff(){ echo $1 > /proc/irq/$IP/smp_affinity_list; echo $2 > /proc/irq/$IU/smp_affinity_list; echo $2 > /proc/irq/$IE/smp_affinity_list; }
measure(){ # $1 label
  sleep $SETTLE; local S=$(date -u +'%F %T') E0=$(date +%s); local c0=$(cat /sys/kernel/irq/$IP/per_cpu_count)
  sleep $MEAS
  { echo "=== $1   [$S UTC, ${MEAS}s]  PPS IRQ per-CPU count before: $c0 after: $(cat /sys/kernel/irq/$IP/per_cpu_count)  gov=$(cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_governor)"
    awk -v s="$S" '$3=="PPS" && $4 ~ /^[0-9]+$/ && ($1" "substr($2,1,8))>=s {print $7}' /var/log/chrony/refclocks.log | python3 -I -c '
import sys,statistics as st
v=[float(x)*1e9 for x in sys.stdin.read().split()]; n=len(v)
d=[b-a for a,b in zip(v,v[1:])]; s=sorted(v); ad=sorted(abs(x) for x in d)
print(f"  raw PPS offset : n={n} stdev={st.pstdev(v):6.0f} ns  p1={s[n//100]:6.0f} p99={s[n*99//100]:6.0f} min={s[0]:6.0f} max={s[-1]:6.0f}")
print(f"  pulse jitter   : stdev(diff)/sqrt2={st.pstdev(d)/2**.5:6.0f} ns   |diff| p99={ad[len(ad)*99//100]:6.0f} max={ad[-1]:6.0f}")'
    awk -v s="$S" '$3=="PPS" && ($1" "$2)>=s {print $7}' /var/log/chrony/tracking.log | python3 -I -c '
import sys,statistics as st
v=[float(x)*1e9 for x in sys.stdin.read().split()]
print(f"  system clock   : n={len(v)} mean={st.mean(v):5.0f} ns stdev={st.pstdev(v):5.0f} ns max|x|={max(abs(x) for x in v):5.0f} ns")'
    journalctl -u phc2sys-gm --since "@$E0" --no-pager -o cat | grep -oP "sys offset\s+\K-?\d+" | python3 -I -c '
import sys,statistics as st
v=sorted(int(x) for x in sys.stdin.read().split()); n=len(v)
print(f"  sys->PHC       : stdev={st.pstdev(v):4.0f} ns p99|x|={sorted(abs(x) for x in v)[n*99//100]} ns")'
  } >> $OUT 2>&1; }
echo "### ASPM experiment $(date -u +%FT%TZ)" >> $OUT
L=/sys/bus/pci/devices/0002:01:00.0/link/l1_aspm
gov ondemand; aff 0-3 0-3; echo 0 > $L; measure "A ASPM L1 off on RP1 link (IRQs CPU0, ondemand)"
aff 3 1;                                 measure "B ASPM off + IRQ split (PPS->CPU3, uart+eth0->CPU1)"
echo 1 > $L; aff 0-3 0-3
echo "### Done $(date -u +%FT%TZ) (ASPM and IRQ affinity restored)" >> $OUT
