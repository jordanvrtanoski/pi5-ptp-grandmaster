# Calibration
## Antenna cable
Cable length times delay per metre (about 5.05 ns/m for solid PE such as RG-174, 4.1 for foam such as RG-6, see the data sheet). Enter it on the page *Antenna and GPS*. One metre of error is about 5 ns.

## Fixed offset
A constant error can remain, because the delay over PCIe is only known as a round trip. For the system clock and NTP it is at most about 0.6 µs. For PTP most of it cancels, because the pulse and the network clock are read over the same link: about 0.11 µs remains if requests to both blocks take equally long (`tools/experiments/rp1-rtt` shows equal round trips). The delay between the network clock and the cable is not included. Only a comparison with a trusted reference shows the sum:
1. Let a PTP device with a PPS output follow this grandmaster over a short direct cable.
2. Compare its pulse with the pulse of the reference on an oscilloscope, both over equal cables.
3. Take the mean of at least 100 pulses. If this clock is 200 ns late, enter `200` as *Calibration offset*, if it is early use a minus sign.
The client adds its own error, so repeat it with another client model.

## Temperature model of your board
The model only acts while GPS is missing. Its coefficients belong to the development unit, and crystals differ. To fit your own:
1. As root, start `tools/temp-log.sh` in one terminal.
2. Run `tools/thermal-cycles.sh` in another. It takes 20 minutes and loads the CPU.
3. Run `tools/phc-temp-model.py`. It fits the first heat cycle and tests the result on the second, which it has not seen.
4. Use the result only if the *temp model* errors are clearly below *plain*. If the two lags are 40 s and 240 s, write the last two coefficients times 1000 into `/etc/modprobe.d/pps-rp1-poll-local.conf`, for example `options pps_rp1_poll tc1_mppb=-5160 tc2_mppb=-20990`. The lags are fixed in the module, other lags need a change in `temp_update()`.
