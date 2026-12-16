#!/bin/bash
mkdir -p /var/lib/ptp-gm/results
# 1 Hz temperature log for oscillator characterisation; keeps copies of the module's per-pulse log
O=/var/lib/ptp-gm/results; mkdir -p $O
RP1=$(for h in /sys/class/hwmon/hwmon*; do [ "$(cat $h/name)" = rp1_adc ] && echo $h/temp1_input; done)
n=0
while :; do
  echo "$(date +%s) $(cat /sys/class/thermal/thermal_zone0/temp) $(cat ${RP1:-/dev/null} 2>/dev/null || echo 0) $(cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq)" >> $O/temp.log
  [ $((n++ % 300)) = 0 ] && cat /sys/kernel/debug/pps_rp1_poll/log > $O/pulses-$(date +%s).log
  sleep 1
done
