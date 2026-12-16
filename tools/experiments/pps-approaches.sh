#!/bin/bash
mkdir -p /var/lib/ptp-gm/results
# Compare capture approaches. Runtime settings only; restored on exit.
OUT=/var/lib/ptp-gm/results/pps-approaches.txt; P=/sys/module/pps_rp1_poll/parameters; SETTLE=60; MEAS=240
IRQPPS=$(dirname $(grep -l 'pps@' /sys/class/pps/pps*/name))
W=$(mktemp -d); 
gov(){ for c in /sys/devices/system/cpu/cpu[0-3]/cpufreq/scaling_governor; do echo $1 > $c; done; }
iso(){ for u in system.slice user.slice init.scope; do systemctl set-property --runtime $u AllowedCPUs=$1; done; }
load_on(){ for i in 1 2 3 4; do systemd-run --quiet --unit=pps-load$i dd if=/dev/zero of=/dev/null bs=64M; done; }
load_off(){ for i in 1 2 3 4; do systemctl stop pps-load$i 2>/dev/null; done; }
restore(){ load_off; iso ""; gov ondemand; echo 1 > $P/mode; rm -rf "$W"; }
trap restore EXIT
seg(){ # label mode governor cpus load
  echo $2 > $P/mode; gov $3; iso "$4"; [ "$5" = load ] && load_on
  sleep $SETTLE; : > $W/irq; local a=$(date +%s) m0=$(cat $P/misses) l0=$(cat $P/late_recovered)
  while [ $(( $(date +%s) - a )) -lt $MEAS ]; do cat $IRQPPS/assert >> $W/irq; sleep 0.9; done
  local b=$(( a + MEAS ))
  { echo "=== $1  [$(date -u -d @$a +%T) UTC, ${MEAS}s] $(( $(cat /sys/class/thermal/thermal_zone0/temp)/1000 ))C missed $(( $(cat $P/misses)-m0 )) late-recovered $(( $(cat $P/late_recovered)-l0 ))"
    /opt/ptp-gm-web/tools/experiments/pps-metrics.py $a $b $W/irq; } >> $OUT 2>&1
  load_off; }
echo "### Approaches started $(date -u +%FT%TZ)" > $OUT
seg "1  polling only"                                   0 ondemand    ""
seg "2  polling+PIO"                                    1 ondemand    ""
seg "3  PIO only"                                       2 ondemand    ""
seg "4  polling+PIO, dedicated CPU3, fixed 1.5 GHz"     1 powersave   0-2
seg "5  PIO only, dedicated CPU3, fixed 1.5 GHz"        2 powersave   0-2
seg "6  polling+PIO, dedicated CPU3, fixed 2.4 GHz"     1 performance 0-2
seg "7  PIO only, dedicated CPU3, fixed 2.4 GHz"        2 performance 0-2
seg "8  polling+PIO, full CPU load, no dedicated CPU"   1 ondemand    ""  load
seg "9  PIO only, full CPU load, no dedicated CPU"      2 ondemand    ""  load
seg "10 PIO only, full CPU load, dedicated CPU3"        2 ondemand    0-2 load
echo "### Done $(date -u +%FT%TZ)" >> $OUT
