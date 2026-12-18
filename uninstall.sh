#!/bin/bash
# Removes the grandmaster. Packages, Docker and the boot configuration stay; --purge also removes settings and results.
[ "$(id -u)" = 0 ] || { echo "Run this with sudo."; exit 1; }
(cd /opt/ptp-gm-web 2>/dev/null && command -v docker >/dev/null && docker compose down --rmi local)
systemctl disable --now ptp-gm-agent ptp-gm-guard ubx-timing ptp-gm-holdover ptp4l-gm eth0-coalesce 2>/dev/null
rm -f /etc/systemd/system/{ptp-gm-agent,ptp-gm-guard,ubx-timing,ptp-gm-holdover,ptp4l-gm,eth0-coalesce}.service
rm -f /etc/systemd/system/chrony.service.d/{wait-pps,wants-gpsd}.conf /etc/systemd/system/gpsd.service.d/{after-chrony,wake-receiver}.conf
rm -f /etc/chrony/conf.d/gps-pps.conf /etc/udev/rules.d/60-gps-pps.rules /etc/tmpfiles.d/ptp-gm.conf /etc/avahi/services/ptp-grandmaster.service
rm -f /etc/modules-load.d/pps-rp1-poll.conf /etc/modprobe.d/pps-rp1-poll.conf /etc/linuxptp/ptp4l-gm.conf /usr/local/sbin/ptp-gm-{passwd,check}
systemctl daemon-reload; systemctl stop chrony; modprobe -r pps_rp1_poll; dkms remove pps-rp1-poll/1.0 --all; rm -rf /usr/src/pps-rp1-poll-1.0 /opt/ptp-gm-web
nft delete table inet ptp_gm 2>/dev/null; systemctl unmask serial-getty@ttyAMA0 2>/dev/null; systemctl start chrony
[ "${1:-}" = --purge ] && rm -rf /etc/ptp-gm /var/lib/ptp-gm
echo "Removed. Still in place: the lines added to /boot/firmware/config.txt, the missing serial console in cmdline.txt,
/etc/default/gpsd and the AppArmor additions. The originals are under /var/backups/ptp-gm."
