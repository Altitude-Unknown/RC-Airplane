# Flight controller firmware

ArduPlane (airplane) and ArduCopter (quad) images that the configurator release
publishes. The release workflow checks `SHA256SUMS`, then packages every
`<board>/arduplane.apj` and `<board>/arducopter.apj` into the release manifest.
`flight_controller_images` lists both vehicles; `flight_controllers` lists only
ArduPlane, because configurators up to 2026.12.12.1 flash every entry there by
board ID. The user picks airplane or quad in Firmware Update; the configurator
downloads that vehicle's images, reboots the connected flight controller into
its bootloader, and writes only the image whose board ID matches the one the
bootloader reports. Changing vehicle erases the board's parameters.

| Board | Board ID | Notes |
| --- | --- | --- |
| ASCENDFCRev2 | 65093 | ASCEND flight controller (V4 hardware). Outputs 1–4 are throttle/aileron/elevator/rudder. Standard mounting (components up, I2C header forward) is `AHRS_ORIENTATION=0`. Onboard GPS over I2C. Ships the flight-tested airplane setup and Bind trim-save (`RC7_OPTION 155`) as defaults. |
| ASCENDFCQuad (`ASCENDFCRev2/arducopter.apj`) | 65093 | The same board flying a quad X on ArduCopter: motors 1–4 on outputs 1–4 (PWM), CH5 Stabilize/AltHold, CH6 AUTO. Bench-tested, not flown yet. Source and test in `provenance.json` (`quad`). |

Each image is built from committed ArduPilot source in a clean checkout and
bench-tested on hardware before it is added here. `provenance.json` records
the source commit, build and checksum.

## Factory test image (not for flight)

`ASCENDFCRev2/factory-test.apj` (board `ASCENDFCRev2Test`, same board ID) is
the bench image used by `fc_board_test.py` to check newly assembled boards; see
the manual's "Board Test For Newly Built Boards". The release workflow only
packages `<board>/arduplane.apj`, so the configurator never installs it. Its
source commit and checksum are in `provenance.json` (`factory_test`) and
`SHA256SUMS`.

## Bootloaders for blank boards

A newly assembled board has an empty STM32. It shows up as the chip's own USB
DFU device (0483:df11), not as a serial port. The configurator bundles
`<Board>/<Board>_bl.bin` and writes it over DFU (`stm32_dfu.py`), only when
the chip is blank where the bootloader goes. The board then restarts as an
ArduPilot bootloader, and the normal `.apj` update runs. The bootloader's
SHA-256 is pinned in `firmware_updater.FC_BOOTLOADERS` and listed in `SHA256SUMS`.

To add or update a board:

1. Build from a clean worktree of the committed source:
   `./waf configure --board <Board> && ./waf plane` (quad: `--board ASCENDFCQuad`, `./waf copter`).
2. Bench-test that exact `.apj` on the board.
3. Copy it to `<Board>/arduplane.apj` (quad: `<Board>/arducopter.apj`), update
   `<Board>/provenance.json`, and regenerate `SHA256SUMS`
   (`shasum -a 256 */arduplane.apj */arducopter.apj */*_bl.bin */factory-test.apj > SHA256SUMS`).
