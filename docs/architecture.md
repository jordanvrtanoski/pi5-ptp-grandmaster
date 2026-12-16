# Architecture
```
 GPS module --serial--> gpsd --> chrony (which second it is) --> system clock --> NTP
     |  \--TIM-TP via gpsd--> ubx-timing --qErr--\
     |                                            v
     +--PPS--> GPIO 18 --> RP1 PIO --> pps_rp1_poll (kernel) --steers--> PHC of eth0 --> ptp4l --> PTP
                                            |                                 ^
                                     /dev/gps-pps-poll --> chrony        class, accuracy
                                                                              |
 browser --> web container --Unix socket--> ptp-gm-agent            ptp-gm-guard
```
| Part | Where | Job |
|---|---|---|
| `pps_rp1_poll` | `kernel/pps-rp1-poll`, DKMS | Times the pulse with the RP1 PIO, steers the PHC, coasts on a temperature model without GPS, simulates faults |
| `ubx-timing` | `host/ubx_timing.py` | Sets up the receiver, passes its per-pulse rounding error to the module |
| `ptp-gm-guard` | `host/guard.py` | Announces clock class and accuracy according to the real state |
| `ptp-gm-agent` | `host/agent.py` | Applies settings, plays scenarios, watches clients, limits NTP to the chosen interfaces |
| web container | `web/` | Page and login. Unprivileged, reaches the agent through one socket only |
| `eth0-coalesce` | `system/systemd` | Short interrupt delays, and transmit checksum offload off: with it on, the driver loses the timestamps of short Ethernet PTP frames |

## Files on the Pi
- `/etc/ptp-gm/`: `config.json`, `scenarios.json`, `clients.json`, `web/web-password` (hash)
- `/etc/linuxptp/ptp4l-gm.conf` and `/etc/modprobe.d/pps-rp1-poll.conf` are written by the agent. Put own module options in another file in `/etc/modprobe.d/`.
- `/run/ptp-gm/`: `receiver.json`, `guard.json`, `override.json` (while a scenario runs)
- `/sys/module/pps_rp1_poll/parameters/`: live values and switches
- `/sys/kernel/debug/pps_rp1_poll/log`: the last 4096 pulses

## Pulse log columns
`real_ns` system time of the pulse, `gap_ns` and `coarse_minus_fine_ns` polling comparison (modes 0 and 1), `ping_spread_ns` disagreement of the pings, `ping_rtt_ns` fastest round trip, `pings_used`, `raw_ps` pulse on the free-running CPU counter, `phc_off_ns` PHC minus raw pulse, `phc_freq_ppb` correction in force, `qerr_ps` the receiver's rounding error (-2147483648: unknown). The steered quantity is `phc_off_ns + qerr_ps/1000`.

## Rules
- Never run `phc2sys` towards eth0 while `steer_phc` is on. Two controllers would fight over one clock.
- CPU 3 hosts the capture thread. The container and the agent stay on CPUs 0 to 2.
