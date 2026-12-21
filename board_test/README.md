# ASCEND Board Test

One bench app to check every ASCEND board and get a pass/fail list of what
to fix. The transmitter, receiver, flight controller and YELLOWSTONE tests work now.
ASCEND Logger, Telemetry PCB, Cutdown and SHERPA are listed but not built yet.

```
python3 ascend_board_test.py
```

Or download the packaged app from the latest RC Configurator release
(`ASCEND-Board-Test-*.zip` for macOS, Windows and Raspberry Pi). Build it
yourself with `python -m PyInstaller --clean --noconfirm "ASCEND Board Test.spec"`;
`--self-test` checks a build without opening a window.

Pick a board, or plug one in: with **Start when a board is plugged in**
ticked, the app recognizes it by its USB ID and starts. After a test it
waits for the board to be unplugged, so a batch goes plug in, test, unplug,
next. Every run is saved to
`<board>_results.csv` in `~/Library/Application Support/ASCEND Board Test/`
(macOS), `%APPDATA%\ASCEND Board Test\` (Windows) or `~/.local/share/ASCEND Board Test/` (Raspberry Pi)
(History shows the latest result for each board), and **Save report** writes
a text report.

## Transmitter (Tx V3)

Plug in the M0 USB port (9) while holding Bind (6) + Aileron Right Trim (11)
(Config Mode). Needs transmitter firmware with the board-test commands.

| Check | How |
| --- | --- |
| M0 answers on USB | `PING`. If it is silent, the app asks the bootloader for its version (`V#`): in the bootloader with no LED means the firmware is waiting for the 32.768 kHz crystal. Silent but not in the bootloader usually means it was switched on in another mode: the app waits for Config Mode (naming the current mode when the ESP32 USB port is plugged in) and fails only if the person says it is in Config Mode, which means it is waiting for the ESP32 at power-up. A run stopped before anything was tested is not saved |
| Firmware | `INFO` has `board_test` |
| ESP32 to M0 link | the role the ESP32 reported over the UART |
| FRAM | `SELFTEST storage=fram` (from `INFO` if SELFTEST does not reply) |
| LoRa radio chip | `SELFTEST` runs `rf95.init()` and puts the radio to sleep; nothing is transmitted. No reply in 10 s fails it and points at the radio and display joints |
| Display | `SELFTEST` writes BOARD TEST; the person confirms |
| Speaker | plays the five-minute alarm; the person confirms |
| Sticks | `IO` raw ADC; each stick must sweep 60% of 0-1023. Endpoints short of the rails are a warning; a throttle whose bottom maps above 1060 us fails (it would lock at power-up) |
| Buttons | `IO` button bits; each of the 9 buttons must be pressed and released. A button down at the start is reported as stuck |
| Radio transmits | optional: switch on normally, then any receiver on USB counts the Tx's packets. Runs before Bluetooth, because simulator mode switches the radio off. Skipped on a Student transmitter, which never uses its radio |
| Bluetooth | restart in simulator mode (Ch5 held); the computer scans for "Altitude RC Tx". On a failure it flags an old pairing on the Mac |

For the last two checks, plug in the ESP32's USB port (10) as well: the app reads the transmitter's mode from the ESP32's `STATUS` and waits until the transmitter is in the right mode. Without that port, the person presses Continue instead.

## Receiver (Rx V5)

Plug in the receiver's USB port. Needs rx firmware v9 for the output checks.

| Check | How |
| --- | --- |
| Firmware, radio chip | `STATUS` |
| Hears a transmitter | `STATUS rx=` rises with any transmitter on |
| Bound | `STATUS accepted=` rises; if not, the app walks through binding |
| Outputs follow the transmitter | `STATUS out=` (v9): sticks sweep 600 us, CH5/CH6 toggle |
| Servo outputs | the person marks each output that moves a servo |

## Flight controller (ASCEND FC Rev.2)

Plug in the STM32 USB-C port. The app offers to install the factory test
firmware (parameters and calibrations are kept), or to replace an older
factory test firmware that has no LED lamp test, and to put the flight
firmware back at the end. The sensor checks come from `fc_board_test.py`.

| Check | How |
| --- | --- |
| IMU, baro, compass, I2C, GPS detected | factory-test STATUSTEXT and SYS_STATUS (see `fc_board_test.py`) |
| Onboard receiver radio, SBUS link | the unbound receiver's SBUS test pattern, or `SBUSTEST` over the receiver's USB |
| GPS 3D fix | waits for a fix with the board under the sky |
| RC channels | a bound transmitter: CH1-4 must sweep, CH5/CH6 must toggle |
| Arming button | an arm attempt (or the refusal message) after the person holds ARM |
| Health LEDs light (lamp test) | the factory test image turns IMU, BARO, MAG and GPS on (MAVLink `MAV_CMD_USER_1`, param1 = seconds); the person marks each lit LED. A dark LED fails, naming its STM32 pin |
| Health LEDs show sensor status | with the lamp test off, the person marks each lit LED; the app compares them with the sensor checks and the live GPS fix (GPS off without a 3D fix is correct). An LED that failed the lamp test is not blamed again |

## YELLOWSTONE

Plug in the YELLOWSTONE to test, running the airborne firmware (2026-12-15 or
newer, which answers `INFO`, `STATUS`, `GPS`, `SELFTEST` and `SEND`). For the
radio checks, keep a known-good YELLOWSTONE running the ground firmware
plugged in as the **reference ground station**. The first time the app sees a
lone ground board, it saves that board's USB serial number in
`yellowstone_reference.txt` (next to the results). From then on, plugging in
the reference doesn't start a test, but any other YELLOWSTONE does. Close the
Ground Station app first, because it holds the reference's port.

Firmware from 2026-12-20 on uses a new radio setting (500 kHz, for FCC Part 15)
that older firmware can't hear. If the board and the reference run firmware
from either side of that date, the radio checks are skipped and the app says
which one to update. A board paired with another flight still passes: the
reference reports its packets as `STATUS,FOREIGN_PACKET` with the pressure, and
`PING` works between any two boards.

| Check | How |
| --- | --- |
| Board answers on USB | `INFO`. A board in its bootloader is asked to start its firmware; if it never comes up, the firmware is waiting for the 32.768 kHz crystal |
| Firmware | `INFO role=airborne ... board_test`. Ground firmware, or airborne firmware without the test commands, fails with what to flash |
| 32.768 kHz crystal | `INFO clock=`: a crystal build that runs proves the crystal starts. A crystalless build is a warning (crystal not tested) |
| GPS, pressure sensor, LoRa chip, SD card | `SELFTEST`: the u-blox answers on I2C, the MS5611 gives a bench pressure (600-1085 hPa) and temperature, the RFM95 version register reads 0x12, and a test file is written, read back and deleted. With no card, the app asks for one |
| Radio transmits | `SEND` makes the board transmit now; the reference must print a telemetry row with the pressure the board just read (within 3 hPa) |
| Radio receives | the reference sends `CMD,PING` (a harmless command type that the airborne firmware counts and never forwards to SHERPA, so no cutdown); the board's `STATUS pings=` must rise |
| GPS 3D fix | `GPS` until a 3D fix, with the board under the sky (Skip allowed) |

## Tests

`python3 test_board_test.py` runs the app against simulated boards.
