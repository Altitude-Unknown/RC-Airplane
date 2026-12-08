Transmitter and receiver firmware update for the new ASCEND Board Test app.
Nothing changes in normal flying, bind, setup or simulator mode.

## Transmitter (M0)

Config Mode gains two read-only commands that the board test uses:

| Command | Reply |
| --- | --- |
| `IO` | Raw stick readings (0-1023) and the state of all nine buttons |
| `SELFTEST` | Whether the LoRa radio chip, display and FRAM answer, and the ESP32's role. The display shows BOARD TEST. The radio is put to sleep and never transmits |

`INFO` also reports `board_test`.

## Receiver (v9)

The `STATUS` USB reply now ends with the servo output pulses:
`out=<throttle>,<aileron>,<elevator>,<rudder>,<ch5>,<ch6>`. Flashing can clear
the bind, so rebind after updating.

Update both with **Download and Flash Latest**. Models are kept. Flight
controller (ArduPlane) firmware is unchanged from 2026.12.7.1.

Includes macOS Apple Silicon ARM64, Windows x64 and Raspberry Pi ARM64 apps,
plus firmware and the SHA-256 manifest.
