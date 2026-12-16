#!/bin/bash
mkdir -p /var/lib/ptp-gm/results
# Round 2: PHC error against the GPS pulse (measured in the module) for each way of steering it.
OUT=/var/lib/ptp-gm/results/pps-round2.txt; P=/sys/module/pps_rp1_poll/parameters; C=/etc/chrony/conf.d/gps-pps.conf
cp $C /var/lib/ptp-gm/results/gps-pps.conf.round2-base
heat_on(){ for i in 1 2 3 4; do systemd-run --quiet --unit=pps-heat$i /bin/sh -c 'while :; do :; done'; done; }
heat_off(){ for i in 1 2 3 4; do systemctl stop pps-heat$i 2>/dev/null; done; }
mem_on(){ for i in 1 2 3 4; do systemd-run --quiet --unit=pps-heat$i dd if=/dev/zero of=/dev/null bs=64M; done; }
final(){ heat_off; cp /var/lib/ptp-gm/results/gps-pps.conf.round2-base $C; systemctl stop phc2sys-gm; echo 600 > $P/gain_permille; echo 1 > $P/steer_phc; systemctl restart chrony; }
trap final EXIT
kern(){ systemctl stop phc2sys-gm; echo $1 > $P/gain_permille; echo 1 > $P/steer_phc; }
chr(){ echo 0 > $P/steer_phc; sed -E "/gps-pps-poll/s/ poll [0-9]+( dpoll [0-9]+)?( maxsamples [0-9]+)? / $1 /" /var/lib/ptp-gm/results/gps-pps.conf.round2-base > $C; systemctl restart chrony; systemctl start phc2sys-gm; }
stat(){ python3 -I - "$1" "$2" "$3" <<'PY' >> $OUT
import sys,statistics as st
n,a,b=sys.argv[1],int(sys.argv[2]),int(sys.argv[3])
v=[int(l.split()[7]) for l in open('/sys/kernel/debug/pps_rp1_poll/log') if l[0]!='#' and a<=round(int(l.split()[0])/1e9)<b]
s=sorted(map(abs,v))
print(f'  {n:10s} n={len(v)}/{b-a} mean {st.mean(v):8.1f} stdev {st.pstdev(v):8.1f} p99|x| {s[len(s)*99//100]:7d} max|x| {s[-1]:7d} ns' if len(v)>9 else f'  {n}: too few ({len(v)})')
PY
}
seg(){ # label settle
  sleep $2; echo "=== $1 [$(date -u +%T)] skipped=$(cat $P/skipped) steps=$(cat $P/phc_steps) $(($(cat /sys/class/thermal/thermal_zone0/temp)/1000))C" >> $OUT
  a=$(date +%s); sleep 150; b=$(date +%s); stat calm $a $b
  heat_on; sleep 120; c=$(date +%s); stat "heating" $b $c; heat_off; sleep 120; d=$(date +%s); stat cooling $c $d; }
echo "### Round 2 started $(date -u +%FT%TZ) (PHC minus GPS pulse)" > $OUT
kern 600; seg "A kernel steering, gain 0.6" 60
kern 300; seg "B kernel steering, gain 0.3" 60
kern 600; mem_on; sleep 30; a=$(date +%s); sleep 120; echo "=== C kernel steering 0.6, full memory load [$(date -u +%T)] skipped=$(cat $P/skipped)" >> $OUT; stat memload $a $(date +%s); heat_off
chr "poll 0 dpoll 0 maxsamples 8"; seg "D chrony every 1 s + phc2sys" 180
chr "poll 4"; seg "E chrony every 16 s + phc2sys (old setup)" 180
echo "### Done $(date -u +%FT%TZ)" >> $OUT
