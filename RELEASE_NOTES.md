Transmitter firmware update: throttle lock and a failed radio now look and
sound different.

## Transmitter fault signals

Both faults used to show the same fast LED blink, so a transmitter with a
dead radio looked like one with its throttle up.

| Fault | LED | Sound |
| --- | --- | --- |
| Throttle high at power-up (safety lock) | Fast blink, as before | Falling two-note warning, repeated every 2 s until you reset with throttle low |
| LoRa radio (RFM95) did not start | Two short flashes, then a pause | None |

A radio that does not start is a hardware fault. The transmitter stops at
startup, in normal and bind mode alike, so it can't bind or fly. Check the
RFM95 joints (SCK, MISO, MOSI, CS D8, RST D4, DIO0 D3, 3.3 V and GND) and look
for a short on the M0. USB config mode still works, because it never starts
the radio.

Nothing else in normal flying, bind, config or setup mode changes. Update the
transmitter with **Download and Flash Latest**. Models are kept.

Receiver (v8) and flight controller (ArduPlane) firmware are unchanged from
2026.12.6.1.

Includes macOS Apple Silicon ARM64, Windows x64 and Raspberry Pi ARM64 apps,
plus firmware and the SHA-256 manifest.
