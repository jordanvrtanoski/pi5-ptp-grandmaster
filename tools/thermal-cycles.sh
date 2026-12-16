#!/bin/bash
mkdir -p /var/lib/ptp-gm/results
trap 'for i in 1 2 3 4; do systemctl stop tcyc$i 2>/dev/null; done' EXIT
date +%s > /var/lib/ptp-gm/results/cycles.start
for c in "4 150" "2 150"; do set -- $c
  sleep 120; for i in $(seq $1); do systemd-run --quiet --unit=tcyc$i /bin/sh -c 'while :; do :; done'; done
  sleep $2; for i in $(seq $1); do systemctl stop tcyc$i; done; sleep 180
done
cat /sys/kernel/debug/pps_rp1_poll/log > /var/lib/ptp-gm/results/cycles.log; date +%s > /var/lib/ptp-gm/results/cycles.end
