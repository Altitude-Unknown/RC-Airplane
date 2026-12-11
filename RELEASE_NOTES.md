Fixes setting a transmitter's role after a firmware update.

- **Role after flashing, fixed.** Updating both transmitter processors now
  flashes the ESP32 first and the M0 second, then sets the role. The restarted
  M0 finds no role and starts in Config Mode, so the role is set straight
  away. Before, reflashing a working transmitter left the M0 flying normally,
  which locks the role, and the configurator asked you to switch the
  transmitter off and on.
- **Clearer role messages.** If the role still cannot be set, the message
  says whether the transmitter is running normally or the ESP32 is not
  hearing the M0, and what to do.

The firmware is unchanged from 2026.12.11.3.

Recent changes, now in all three apps where they apply:

- **Role after flashing.** Flashing a transmitter's ESP32 keeps a Student a
  Student; any other board becomes Instructor (Master), so a freshly flashed
  transmitter no longer sticks in Config Mode.
- **Trainer model.** Connecting to a transmitter with no models adds a
  "Trainer" model: random bind code, 40% expo on aileron, elevator and rudder,
  and a 30% aileron rate.
- **No throttle rates or expo.** Throttle is always full-range and linear.
- **Board Test:** the transmitter's radio is checked before Bluetooth and the
  app waits for the right mode instead of failing; the flight controller has a
  lamp test plus a separate check that each LED shows its sensor's status.

ASCEND Flight Control is a **beta**: back up your settings (**Aircraft
Settings → Save Backup…**) before changing anything.

## Download

| App | Mac (Apple silicon) | Windows 10/11 (64-bit) | Raspberry Pi 4/5 (64-bit) |
| --- | --- | --- | --- |
| RC Configurator | `Altitude-Unknown-RC-Configurator-macOS-ARM64.zip` | `Altitude-Unknown-RC-Configurator-Windows-x64.zip` | `Altitude-Unknown-RC-Configurator-Raspberry-Pi-ARM64.zip` |
| ASCEND Flight Control | `ASCEND-Flight-Control-macOS-ARM64.zip` | `ASCEND-Flight-Control-Windows-x64.zip` | `ASCEND-Flight-Control-Raspberry-Pi-ARM64.zip` |
| ASCEND Board Test | `ASCEND-Board-Test-macOS-ARM64.zip` | `ASCEND-Board-Test-Windows-x64.zip` | `ASCEND-Board-Test-Raspberry-Pi-ARM64.zip` |

**Mac:** unzip, drag the app into Applications, and open it.
**Windows:** unzip and run the `.exe`. If Windows shows "Windows protected
your PC", click **More info → Run anyway**.
**Raspberry Pi:** unzip and run the app. ASCEND Flight Control also has an
`./install.sh` that adds it to the Programming menu. To use USB, your user
must be in the `dialout` group.

The firmware files and the SHA-256 manifest are attached too; the RC
Configurator's firmware updater downloads them for you.
