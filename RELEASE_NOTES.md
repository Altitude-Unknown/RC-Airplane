Quad flight controller firmware, installed from the apps.

- **Quad firmware in every release.** The release now carries ArduCopter
  firmware for the ASCEND flight controller (board ASCENDFCQuad, git 87d03f82)
  next to the airplane firmware. It is bench-tested but has not flown yet.
- **Firmware Update:** choose **Flight controller — quadcopter (ArduCopter)**
  to install the latest quad firmware, or **Flight controller — airplane
  (ArduPlane)** for the airplane. Updating keeps a board's parameters;
  changing a board between airplane and quad erases them, and the app says so
  before it starts. ASCEND Flight Control also names the vehicle the connected
  board runs.
- **Quad tab → Firmware** (ASCEND Flight Control) explains the steps and opens
  the quad firmware update.

Configurators older than this release only ever install the airplane firmware.

Previous release (2026.12.12.1): Quad models in the RC Configurator and the
transmitter, and the Quad tab in ASCEND Flight Control (motor test, ESC
calibration, motor spin, Quad Settings).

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
