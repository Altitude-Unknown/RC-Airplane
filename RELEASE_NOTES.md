New receiver firmware (v8) that lets a newly built ASCEND flight controller
be checked on the bench without a transmitter.

## Receiver firmware v8: board-test pattern

An **unbound** receiver now sends a fixed SBUS test pattern. That covers a
new board, and any receiver right after a firmware update, because updating
clears the bind. The flight controller can then show that its built-in
receiver, the radio chip and the SBUS link to the STM32 all work, with no
transmitter on. The pattern stops for good once the receiver is bound.
Bound receivers behave exactly as before.

The pattern can't arm the flight controller:

- **Throttle (CH3) is 900 µs**, below ArduPlane's throttle-failsafe level
  (950). ArduPlane stays in radio failsafe and reports "PreArm: Radio
  failsafe on". This was checked on an ASCEND FC V4.
- **CH5–CH7 stay low**, so the pattern never selects AUTO and never sends a
  trim-save.
- **CH8 reports the LoRa radio:** 1800 µs if the RFM95W answered at startup,
  1200 µs if it didn't.

The receiver also accepts a new USB command, `SBUSTEST`, which sends the
pattern for 3 s on demand. It's refused while a transmitter link is live or
the receiver is armed.

**After updating a receiver, rebind it to its transmitter as usual.** Until
you do, it sends the test pattern instead of nothing.

## Board test for new ASCEND flight controllers

The repository has a new bench script, `fc_board_test.py`, with a matching
ASCEND FC test image (not for flight, and never installed by the
configurator). The script checks the IMU, barometer, compass, GPS, I2C bus,
receiver radio and receiver-to-STM32 link. It names the part to fix, for
example "PROM reads all FFFF: check CSB and PS on the MS5611", and keeps a
log for each board. It needs only the flight controller's USB cable. See
"Board Test For Newly Built Boards" in the manual.

Transmitter and flight controller (ArduPlane) firmware are unchanged from
2026.12.4.1.

Includes macOS Apple Silicon ARM64, Windows x64 and Raspberry Pi ARM64 apps,
plus firmware and the SHA-256 manifest.
