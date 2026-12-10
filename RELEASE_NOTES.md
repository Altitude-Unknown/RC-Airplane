The ASCEND Board Test app now comes ready to run for macOS, Windows and
Raspberry Pi, with fixes from the first hardware run. The RC Configurator,
transmitter, receiver and flight controller firmware are unchanged from
2026.12.8.1.

## ASCEND Board Test

One bench app for the transmitter, receiver and flight controller. Plug a
board in and it is recognized, tested and given a pass/fail list with what to
fix. Download `ASCEND-Board-Test-*.zip` for your computer.

Fixes from the first run on a transmitter:

- **No status LED, the Tx only appears after a double-tap of reset:** the app
  now sees that the Tx is in its bootloader and points at the 32.768 kHz
  crystal (PA00/PA01) and its load capacitors. The firmware waits for that
  crystal before USB starts, so a bad joint looks like a dead board.
- **M0 on USB but silent:** the fixes now explain that it is waiting for the
  ESP32, how to tell whether the ESP32's firmware is running from its own USB
  port, and to check its 3.3 V and GND joints if it will not stay up after
  flashing.
- **No SELFTEST reply:** the app now waits 10 s, says whether the M0 is still
  answering, points at the radio and display joints, and still reports the
  FRAM and the ESP32 link from `INFO` instead of skipping them.
- **Bluetooth not found:** the fixes now flag an old "Altitude RC Tx" pairing
  on the Mac, which can hide the transmitter from the scan.
- The packaged app installs the flight controller's factory test and flight
  firmware itself, like the Configurator does.

Includes macOS Apple Silicon ARM64, Windows x64 and Raspberry Pi ARM64 apps
for both the RC Configurator and the ASCEND Board Test, plus firmware and the
SHA-256 manifest.
