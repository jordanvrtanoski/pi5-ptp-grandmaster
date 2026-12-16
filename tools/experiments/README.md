# Experiments behind the whitepaper
Run as root on an installed system that nobody depends on: the scripts load the CPU, change the steering and restart services. Results go to `/var/lib/ptp-gm/results/`. Paths were generalised after the original runs.

| Script | Minutes | Question |
|---|---|---|
| `pps-jitter-exp.sh`, `pps-aspm-exp.sh` | 45 | Do interrupt affinity, CPU clock or PCIe power saving help an interrupt-timed pulse? |
| `pps-approaches.sh` | 50 | Polling, PIO or both? Dedicated CPU? Behaviour under load? |
| `pps-round2.sh` | 45 | Kernel steering against chrony with phc2sys, while heating and cooling |
| `coast-test.sh` | 30 | Drift without GPS, with and without temperature model |
| `qerr-ab.sh` | 24 | Does the receiver's rounding report help? |
| `rp1-rtt/` (`make -C /lib/modules/$(uname -r)/build M=$PWD modules`, `insmod rp1_rtt.ko`, `dmesg`) | 1 | Are reads from the GPIO and Ethernet blocks equally slow? The module prints and unloads itself, so `insmod` reports an error. |
| `osc-drift.py`, `servo-sim.py`, `pps-ab.py` | | Analysis |

The comparisons with `phc2sys` need `phc2sys-gm.service` from this directory in `/etc/systemd/system/`. Start it only through the scripts, and stop `ptp-gm-agent` during the tests.
