# Troubleshooting
Run `sudo ptp-gm-check` first.

| What you see | Cause and remedy |
|---|---|
| No data from the GPS module | TxD and RxD swapped, or a login console on the port. TxD of the module goes to pin 10. |
| Data but no position fix | Antenna view. Below about 30 dBHz the fix is slow or unstable. |
| Fix but no pulses | PPS wire not on pin 12, or the pulse overlay is not loaded. |
| `pulses` grows but class stays 248 | Offset above 1 µs or chrony has not numbered the seconds yet. Wait a minute, then look at `chronyc sources`. |
| Offset jumps all the time | `phc2sys` is running on eth0. Disable it. |
| Pulses missed around a restart | chrony and gpsd reconfigure the receiver when they start. Avoid restarts while clients depend on the clock. |
| `timed out while polling for tx timestamp` | Transmit checksum offload is on. `systemctl restart eth0-coalesce`. |
| Wi-Fi cannot be chosen for PTP | The Pi's Wi-Fi chip has no transmit timestamps. |
| Module missing after a kernel update | `dkms status`. Install the headers of the new kernel and run `dkms autoinstall`. |
| `.local` name not found | mDNS does not cross routers. Use the address or a DNS entry. |
