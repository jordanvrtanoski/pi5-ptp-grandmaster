#!/bin/bash
mkdir -p /var/lib/ptp-gm/results
# Simulated GPS loss: 60 s coasts, idle and during heat-up, with and without temperature model.
P=/sys/module/pps_rp1_poll/parameters; OUT=/var/lib/ptp-gm/results/coast-test.txt
heat(){ for i in 1 2 3 4; do if [ $1 = on ]; then systemd-run --quiet --unit=ct$i /bin/sh -c 'while :; do :; done'; else systemctl stop ct$i 2>/dev/null; fi; done; }
trap 'heat off; echo 0 > $P/coast_test; echo 1 > $P/temp_comp' EXIT
coast(){ a=$(date +%s); echo 1 > $P/coast_test; sleep 61; echo 0 > $P/coast_test; sleep 1
 awk -v a=$a -v l="$1" '!/^#/{t=int($1/1e9+.5)-a; if(t==10||t==30||t==60)o[t]=$8; if(t>0&&t<=30){x=$8<0?-$8:$8; if(x>m)m=x}} END{printf "%-34s offset after 10 s %6d  30 s %6d  60 s %6d ns\n",l,o[10],o[30],o[60]}' /sys/kernel/debug/pps_rp1_poll/log >> $OUT; }
echo "### started $(date -u +%FT%TZ)" > $OUT
sleep 240
for n in 1 2; do for tc in 1 0; do
  echo $tc > $P/temp_comp; l=$([ $tc = 1 ] && echo "temp model" || echo "no model  ")
  coast "run $n, $l, steady"; sleep 45; heat on; sleep 10; coast "run $n, $l, heating"; heat off; sleep 200
done; done
echo "### Done $(date -u +%FT%TZ)" >> $OUT
