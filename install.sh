#!/bin/bash
# Installs the GPS-disciplined PTP grandmaster on a Raspberry Pi 5. Safe to run again: it updates the
# program files and keeps the settings, scenarios, client names and web password.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")"
A=/opt/ptp-gm-web; V=1.0; MOD=pps-rp1-poll; WEB=1; FORCE=0; B=/var/backups/ptp-gm/$(date +%Y%m%d-%H%M%S)
usage(){ echo "usage: sudo ./install.sh [--no-web] [--force]
  --no-web  do not install Docker and the web page (settings then live in /etc/ptp-gm/config.json)
  --force   continue although a hardware or system check failed"; }
for a in "$@"; do case $a in --no-web) WEB=0;; --force) FORCE=1;; -h|--help) usage; exit 0;; *) usage; exit 2;; esac; done
say(){ printf '\n== %s\n' "$*"; }
bad(){ echo "PROBLEM: $*" >&2; [ $FORCE = 1 ] || { echo "Nothing more was changed. Use --force to continue anyway." >&2; exit 1; }; }
[ "$(id -u)" = 0 ] || { echo "Run this with sudo." >&2; exit 1; }

say "Checking the hardware and system"
grep -qa 'brcm,bcm2712' /proc/device-tree/compatible 2>/dev/null || bad "this is not a Raspberry Pi 5 or Compute Module 5. The module uses the RP1 chip found only there."
. /etc/os-release; [ "${ID:-}" = ubuntu ] || bad "this was developed and tested on Ubuntu 26.04 for Raspberry Pi, not on ${PRETTY_NAME:-this system}."
[ -d /sys/class/net/eth0 ] || bad "there is no wired interface named eth0."
[ "$(cat /sys/class/ptp/ptp0/clock_name 2>/dev/null)" = gem-ptp-timer ] || bad "/dev/ptp0 is not the Pi's Ethernet clock (gem-ptp-timer)."
BOOT=(); for d in /boot/firmware/current /boot/firmware/new /boot/firmware; do [ -f $d/cmdline.txt ] && BOOT+=($d/cmdline.txt); done
CFG=/boot/firmware/config.txt; [ -f $CFG ] && [ ${#BOOT[@]} -gt 0 ] || bad "the boot files under /boot/firmware were not found."
if find /boot/firmware /usr/lib/firmware -name pps-rp1.dtbo -print -quit 2>/dev/null | grep -q .; then OVL=pps-rp1; else OVL=pps-gpio,gpiopin=18; fi
echo "ok: $(tr -d '\0' < /proc/device-tree/model), $PRETTY_NAME, kernel $(uname -r)"

say "Installing packages"
export DEBIAN_FRONTEND=noninteractive
P="chrony gpsd gpsd-clients python3-gps pps-tools linuxptp ethtool tcpdump nftables build-essential dkms linux-headers-$(uname -r) avahi-daemon avahi-utils libnss-mdns"
apt-cache show linux-headers-raspi >/dev/null 2>&1 && P="$P linux-headers-raspi"      # headers for future kernels
if [ $WEB = 1 ]; then command -v docker >/dev/null || P="$P docker.io"; docker compose version >/dev/null 2>&1 || P="$P docker-compose-v2 docker-buildx"; fi
apt-get update -q; apt-get install -y -q $P
grep -q pio_open /lib/modules/$(uname -r)/build/include/linux/pio_rp1.h 2>/dev/null || bad "this kernel has no driver interface for the RP1 PIO (linux/pio_rp1.h)."

# keeps a copy of every file that is replaced and differs
put(){ local m=$1 s=$2 d=$3; if [ -e "$d" ] && ! cmp -s "$s" "$d"; then mkdir -p "$B$(dirname "$d")"; cp -a "$d" "$B$d"; fi; install -D -m "$m" "$s" "$d"; }

say "Preparing the boot configuration"
REBOOT=0; mkdir -p "$B"; cp "$CFG" "$B/config.txt"
grep -qE '^dtoverlay=pps-(rp1|gpio)' $CFG || { printf '\n[all]\n# GPS pulse on GPIO 18 (pin 12)\ndtoverlay=%s\n' "$OVL" >> $CFG; REBOOT=1; }
grep -qE '^enable_uart=1' $CFG || { printf '\n[all]\nenable_uart=1\n' >> $CFG; REBOOT=1; }
for f in "${BOOT[@]}"; do   # the GPS module needs the serial port that Linux uses as a console
  if grep -qE 'console=(serial0|ttyAMA0)' "$f"; then cp "$f" "$B/$(echo "$f" | tr / _)"; sed -i -E 's/console=(serial0|ttyAMA0)(,[0-9a-z]+)? ?//g' "$f"; REBOOT=1; fi; done
systemctl mask --now serial-getty@ttyAMA0.service >/dev/null 2>&1 || true

say "Stopping a running older version"
systemctl stop ptp-gm-agent ptp-gm-guard ubx-timing ptp-gm-holdover 2>/dev/null || true
systemctl disable --now phc2sys-gm 2>/dev/null || true      # would fight the kernel module over the same clock

say "Building the kernel module"
rm -rf /usr/src/$MOD-$V.new; cp -r kernel/pps-rp1-poll /usr/src/$MOD-$V.new
dkms remove $MOD/$V --all >/dev/null 2>&1 || true
rm -rf /usr/src/$MOD-$V; mv /usr/src/$MOD-$V.new /usr/src/$MOD-$V
dkms add $MOD/$V >/dev/null; dkms install $MOD/$V

say "Installing programs and settings"
mkdir -p $A /etc/ptp-gm/web /var/lib/ptp-gm/results; rm -rf $A/{host,web,tools}
cp -r host web tools compose.yaml $A/; chmod 755 $A/host/*.py $A/tools/*.* $A/tools/experiments/*.sh $A/tools/experiments/*.py
install -m 755 host/ptp-gm-passwd host/ptp-gm-check /usr/local/sbin/
for u in eth0-coalesce ptp4l-gm ptp-gm-guard ubx-timing ptp-gm-agent ptp-gm-holdover; do put 644 system/systemd/$u.service /etc/systemd/system/$u.service; done
for u in chrony gpsd; do for f in system/systemd/$u.service.d/*.conf; do put 644 $f /etc/systemd/system/$u.service.d/$(basename $f); done; done
put 644 system/modules-load.d/pps-rp1-poll.conf /etc/modules-load.d/pps-rp1-poll.conf
[ -f /etc/modprobe.d/pps-rp1-poll.conf ] || put 644 system/modprobe.d/pps-rp1-poll.conf /etc/modprobe.d/pps-rp1-poll.conf
put 644 system/udev/60-gps-pps.rules /etc/udev/rules.d/60-gps-pps.rules
put 644 system/chrony/gps-pps.conf /etc/chrony/conf.d/gps-pps.conf
put 644 system/gpsd/gpsd.default /etc/default/gpsd
put 644 system/tmpfiles.d/ptp-gm.conf /etc/tmpfiles.d/ptp-gm.conf
put 644 system/avahi/ptp-grandmaster.service /etc/avahi/services/ptp-grandmaster.service
for p in gpsd ptp4l; do put 644 system/apparmor/usr.sbin.$p /etc/apparmor.d/local/usr.sbin.$p; [ -f /etc/apparmor.d/usr.sbin.$p ] && apparmor_parser -r /etc/apparmor.d/usr.sbin.$p || true; done
cp -an /etc/avahi/avahi-daemon.conf "$B/avahi-daemon.conf" 2>/dev/null || true
python3 -I - <<'PY'
import re
p='/etc/avahi/avahi-daemon.conf'; s=open(p).read(); o=s
for sec,k,v in (('server','use-ipv4','yes'),('server','use-ipv6','no'),('server','allow-interfaces','eth0,wlan0'),('publish','publish-workstation','no'),('publish','publish-aaaa-on-ipv4','no')):
    if k=='allow-interfaces' and re.search(r'(?m)^allow-interfaces=',s): continue   # keep an own choice
    s=re.sub(r'(?m)^#?\s*%s=.*\n'%re.escape(k),'',s); s=s.replace('[%s]\n'%sec,'[%s]\n%s=%s\n'%(sec,k,v),1)
if s!=o: open(p,'w').write(s)
PY
# first configuration files, only where there are none yet
python3 -I $A/host/agent.py --init
systemd-tmpfiles --create /etc/tmpfiles.d/ptp-gm.conf
if [ ! -f /etc/ptp-gm/web/web-password ]; then /usr/local/sbin/ptp-gm-passwd --generate; NEWPW=1; fi

say "Enabling the services"
udevadm control --reload; systemctl daemon-reload
systemctl enable -q chrony gpsd avahi-daemon eth0-coalesce ptp-gm-guard ubx-timing ptp-gm-agent ptp-gm-holdover
if [ $WEB = 1 ]; then systemctl enable -q --now docker; (cd $A; docker compose up -d --build); fi

# running now is only possible when the pulse input is already active
grep -qs '^pps@' /sys/class/pps/pps*/name || REBOOT=1
grep -qE 'console=(serial0|ttyAMA0)' /proc/cmdline && REBOOT=1
if [ $REBOOT = 0 ]; then
  say "Starting"
  systemctl stop chrony gpsd; modprobe -r pps_rp1_poll 2>/dev/null || true; modprobe pps_rp1_poll; udevadm trigger -s pps; udevadm settle
  systemctl restart eth0-coalesce avahi-daemon; systemctl start chrony gpsd ptp-gm-guard ubx-timing ptp-gm-agent ptp-gm-holdover
fi
say "Installed"
[ -z "$(ls -A "$B" 2>/dev/null)" ] || echo "Copies of replaced files: $B"
[ $WEB = 1 ] && echo "Web page: http://$(hostname).local:8080"
[ -n "${NEWPW:-}" ] && echo "Web password: sudo cat /root/ptp-gm-password.txt   (change it with: sudo ptp-gm-passwd)"
if [ $REBOOT = 1 ]; then echo "Now reboot, wait 3 minutes, then run: sudo ptp-gm-check"; else echo "Wait 1 minute, then run: sudo ptp-gm-check"; fi
