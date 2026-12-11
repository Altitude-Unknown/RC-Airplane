RC Configurator defaults that save setup time on new transmitters. The
ASCEND Board Test and the transmitter, receiver and flight controller firmware
are unchanged from 2026.12.11.1.

- **Role after flashing.** Flashing a transmitter's ESP32 used to erase its
  Instructor / Student role, leaving it stuck in Config Mode. The configurator
  now reads the role first and sets it again afterward: a Student stays a
  Student, and a new or unconfigured board becomes Instructor (Master).
- **Trainer model.** Connecting to a transmitter with no models adds a
  "Trainer" model and makes it active: random bind code, 40% expo on aileron,
  elevator and rudder, and a 30% aileron rate. Existing models are untouched.
- **No throttle rates or expo.** The channel table no longer offers rate or
  expo for throttle, and every saved model uses full-range, linear throttle.
  Loading and saving an older model that had throttle rate or expo resets
  them.

Includes macOS Apple Silicon ARM64, Windows x64 and Raspberry Pi ARM64 apps
for both the RC Configurator and the ASCEND Board Test, plus firmware and the
SHA-256 manifest.
