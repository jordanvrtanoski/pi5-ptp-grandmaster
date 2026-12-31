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
| `pps_rp1_poll` | `kernel/pps-rp1-poll`, DKMS | Times the pulse with the RP1 PIO, steers the PHC, coasts on a drift model without GPS, simulates faults |
| `ptp-gm-holdover` | `host/holdover.py` | Learns how the crystal drifts and gives the module its prediction for the time without GPS |
| `ubx-timing` | `host/ubx_timing.py` | Sets up the receiver, passes its per-pulse rounding error to the module |
| `ptp-gm-guard` | `host/guard.py` | Announces clock class and accuracy according to the real state |
| `ptp-gm-agent` | `host/agent.py` | Applies settings, plays scenarios, watches clients, limits NTP to the chosen interfaces |
| web container | `web/` | Page and login. Unprivileged, reaches the agent through one socket only |
| `eth0-coalesce` | `system/systemd` | Short interrupt delays, and transmit checksum offload off: with it on, the driver loses the timestamps of short Ethernet PTP frames |

## Files on the Pi
- `/etc/ptp-gm/`: `config.json`, `scenarios.json`, `clients.json`, `web/web-password` (hash)
- `/etc/linuxptp/ptp4l-gm.conf` and `/etc/modprobe.d/pps-rp1-poll.conf` are written by the agent. Put own module options in another file in `/etc/modprobe.d/`.
- `/var/lib/ptp-gm/holdover.json`: the last 3 hours the drift model learns from
- `/run/ptp-gm/`: `holdover.json` (state and weights of the drift model), `receiver.json`, `guard.json`, `override.json` (while a scenario runs)
- `/sys/module/pps_rp1_poll/parameters/`: live values and switches
- `/sys/kernel/debug/pps_rp1_poll/log`: the last 4096 pulses

## Pulse log columns
`real_ns` system time of the pulse, `gap_ns` and `coarse_minus_fine_ns` polling comparison (modes 0 and 1), `ping_spread_ns` disagreement of the pings, `ping_rtt_ns` fastest round trip, `pings_used`, `raw_ps` pulse on the free-running CPU counter, `phc_off_ns` PHC minus raw pulse, `phc_freq_ppb` correction in force, `qerr_ps` the receiver's rounding error (-2147483648: unknown). The steered quantity is `phc_off_ns + qerr_ps/1000`.

## Without GPS
The module keeps the last steering rate and adds a correction for the crystal's drift. Two models exist:

- **Fixed temperature model** in the module: two fixed weights on the CPU temperature (40 s and 240 s averages). Always available.
- **Learned model** in `ptp-gm-holdover`: while GPS is present it compares the correction the crystal needed with four measurements that also work without GPS. The measurements are the rate of the PHC crystal against the CPU counter crystal, the CPU temperature, the temperature of the power chip and the fan speed. Each enters with its value and with its value minus its own 10-minute average. The weights are updated with every 10-second sample; an older sample counts for about a third after the memory time (`learn_memory_min`, 45 minutes by default), and new weights are taken into use every 5 minutes.

The helper writes its prediction to the module parameter `ext_mppb` once a second. When the pulses stop, the module applies the change of that value (`coast_src` shows 2). If the value is older than `ext_max_age_s`, or the helper has not learned enough yet (about one memory length after a start), the fixed model is used (`coast_src` 1). If the helper stops during a loss, the module keeps what it had added and goes on with the fixed model. During a fast CPU temperature change the helper follows the fixed model, because the two crystals then heat up at different speeds.

In a replay of 8 days of recordings the learned model had a typical error of 1.1 µs after 10 minutes and 17 µs after 60 minutes, against 1.8 and 47 µs for the fixed model. In 1 of 20 cases it was above 9 µs after 10 minutes. The largest errors were not smaller: room temperature steps and CPU load are what it cannot see in time. Updating the weights continuously with a short memory was about 15 to 25 % better than refitting every 30 minutes from 3 hours; lagged copies of the inputs and longer memories were worse.

### What is announced without GPS
Every 5 minutes the helper works out what a GPS loss would have cost at every moment of the last 3 hours, for losses of 10 s to 60 min, with the predictions it had made at the time. The largest error per duration, times a safety factor of 2, goes to `/run/ptp-gm/holdover.json`, once for the learned and once for the fixed model. During a loss the guard reads the figure for the model the module is using (`coast_src`) and the time since the last pulse, and announces the smallest PTP accuracy code that covers it, never a better one than when locked. Without the helper it uses a cautious line of 200 ns plus 150 ns per second. A loss shorter than `hold_quiet_s` is tolerated: the class stays at the locked class and only the accuracy code follows the expected error. After that the holdover class is announced until `hold_max_s` has passed since the last pulse. If `hold_max_ns` is set, both phases end as soon as the expected error exceeds it. All of this is set on the *GPS loss* page.

## Rules
- Never run `phc2sys` towards eth0 while `steer_phc` is on. Two controllers would fight over one clock.
- CPU 3 hosts the capture thread. The container and the agent stay on CPUs 0 to 2.
