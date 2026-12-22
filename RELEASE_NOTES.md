Mission table fix, and the ASCEND Board Test for YELLOWSTONE.

- **ASCEND Flight Control:** the mission table's **Alt** and **Speed**
  column headings now show the units (for example "Alt m" or "Alt ft") as soon as the
  app starts. Before, they showed "Alt {alt}" and "Speed {speed}" until the
  Units preference was changed.
- **ASCEND Board Test:** new YELLOWSTONE test for the airborne and ground
  boards. It works with the December 2026 YELLOWSTONE firmware and the older
  firmware, and says so when the two boards run different radio settings
  instead of reporting a radio failure.

The RC Configurator and the transmitter, receiver and flight controller
firmware are unchanged.

Previous release (2026.12.13.1): quad firmware (ArduCopter) for the ASCEND
flight controller, installed from **Firmware Update**.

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
