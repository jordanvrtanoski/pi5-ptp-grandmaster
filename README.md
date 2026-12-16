# GPS-disciplined PTP grandmaster on a Raspberry Pi 5

Turns a Raspberry Pi 5 and a low-cost GPS module with a pulse output into a PTP grandmaster and NTP server for a telecom lab. A kernel module times the GPS pulse in hardware and steers the clock of the Ethernet port directly. A web page monitors the clock, configures it and LinuxPTP, and plays faults on purpose.

**Measured on the development unit, against the GPS pulse:** 16 ns standard deviation and 53 ns worst error over 15 minutes with two CPU heat-ups. This is not the error against UTC: the GPS module's own error (tens of ns), the antenna cable, the network port's internal delay and a fixed delay inside the Pi come on top. That last one is estimated at up to 0.11 µs for PTP and is up to 0.6 µs for NTP. The separate whitepaper explains the design and all tests.

## What you need
- Raspberry Pi 5 or Compute Module 5 with **Ubuntu 26.04** for Raspberry Pi, internet access, wired port `eth0`
- u-blox NEO-7M module with antenna and **PPS output**. Another u-blox 7 module should work. Other makes need changes in `host/ubx_timing.py`.
- An antenna with an open view of the sky

## Wiring
| GPS module | Pi 5 header |
|---|---|
| VCC | pin 1 (3.3 V) |
| GND | pin 6 |
| TxD | pin 10 (GPIO 15, RXD) |
| RxD | pin 8 (GPIO 14, TXD) |
| PPS | pin 12 (GPIO 18) |

The two data lines are crossed. GPIO inputs of the Pi tolerate 3.3 V only: measure the module's outputs if it runs from 5 V. Switch the Pi off before wiring.

## Install
```
git clone <this repository> && cd pi5-ptp-grandmaster
sudo ./install.sh
sudo reboot
```
Wait 3 minutes after the reboot. A module that was never used here may need 15 minutes for its first fix. Then:
```
sudo ptp-gm-check
```
It tests every stage from the wiring to the web page and names a remedy for each problem. Start with the first one.

Open `http://<hostname>.local:8080`. The password is in `/root/ptp-gm-password.txt`, change it with `sudo ptp-gm-passwd`. Then set the **length of your antenna cable** on the page *Antenna and GPS*.

The installer can be run again to update. It keeps settings and password, and copies every file it replaces to `/var/backups/ptp-gm/`. `--no-web` leaves out Docker and the page. `sudo ./uninstall.sh` removes everything except packages and boot settings.

## Give each device its own name
`sudo hostnamectl set-hostname ptp-gm-02`, and reboot. The `.local` name follows.

## Security
The page uses plain HTTP and everyone on the network can view it. Changes need the password. Use it on a trusted lab network only.

## More
- [docs/architecture.md](docs/architecture.md): parts, files and how they work together
- [docs/calibration.md](docs/calibration.md): antenna cable, fixed offset, temperature model of your own board
- [docs/troubleshooting.md](docs/troubleshooting.md): problems we met and their causes
- `tools/`: measurement tools. `tools/experiments/`: the scripts behind the whitepaper's tests
- Tests without hardware: `python3 -m unittest discover -s tests`

## License
GPL-2.0, see [LICENSE](LICENSE).
