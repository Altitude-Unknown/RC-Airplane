Quadcopter support for the ASCEND flight controller running ArduCopter.

- **Quad models (RC Configurator).** **New Quad** makes a model of the new
  **Quadcopter** aircraft type: the flight controller does all the mixing, so
  trims, subtrim, the aileron-rudder mix and mode-linked rates are off, and
  the sticks always center at 1500. **D10** toggles CH5 (Stabilize / AltHold)
  and **D7** toggles CH6 (AUTO), as on the airplane. Saving a Quad model needs
  the transmitter M0 firmware from this release.
- **Transmitter firmware.** The M0 recognizes Quad models: trim buttons do
  nothing and stored subtrim is ignored. Airplane models are unchanged.
- **Quad tab (ASCEND Flight Control).** When a quad connects, the app switches
  to quad mode by itself: Copter settings, a Calibration tab worded for a
  quad, and a new **Quad** tab with a motor order diagram and props-off motor
  test, guided ESC calibration, motor spin setup, and Quad Settings (flight
  modes, return home, speeds, limits, failsafes, geofence, arming). Airplane
  Aircraft Settings is hidden while a quad is connected.
- **Quad missions.** Uploads to a quad use ground speed, hold time at
  waypoints, and a straight-up takeoff.

The quad flight controller firmware is not part of this release yet.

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
