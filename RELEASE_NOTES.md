ASCEND Board Test fixes from a full bench run of a transmitter and a flight
controller. The RC Configurator, transmitter and receiver firmware are
unchanged from 2026.12.10.2.

**Transmitter test**
- The radio check now runs before the Bluetooth check, because simulator
  mode (needed for Bluetooth) switches the radio off.
- With the ESP32 USB port (10) plugged in, the app reads the transmitter's
  mode and waits for the right one: switched on normally for the radio check,
  simulator mode for Bluetooth.
- Switching the transmitter on in the wrong mode is no longer a failure: the
  app shows which mode it is in and waits for Config Mode. A run stopped
  before anything was tested is not saved.
- The radio check is skipped on a Student transmitter, which never uses its
  own radio.

**Flight controller test**
- The LED check is now two checks. A lamp test turns every health LED on to
  prove the LEDs work, then a status check confirms each LED shows its
  sensor's real state. The GPS LED being off indoors without a fix is now
  correct, not a failure.
- New factory test firmware with the lamp test. The app offers to replace an
  older factory test firmware.

Includes macOS Apple Silicon ARM64, Windows x64 and Raspberry Pi ARM64 apps
for both the RC Configurator and the ASCEND Board Test, plus firmware and the
SHA-256 manifest.
