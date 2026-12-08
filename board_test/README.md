# ASCEND Board Test

One bench app to check every ASCEND board and get a pass/fail list of what
to fix. The transmitter, receiver and flight controller tests work now.
YELLOWSTONE, ASCEND Logger, Telemetry PCB, Cutdown and SHERPA are listed but
not built yet.

```
python3 ascend_board_test.py
```

Pick a board, or plug one in: with **Start when a board is plugged in**
ticked, the app recognizes it by its USB ID and starts. After a test it
waits for the board to be unplugged, so a batch goes plug in, test, unplug,
next. Every run is saved to
`~/Library/Application Support/ASCEND Board Test/<board>_results.csv`
(History shows the latest result for each board), and **Save report** writes
a text report.

## Transmitter (Tx V3)

Plug in the M0 USB port (9) while holding Bind (6) + Aileron Right Trim (11)
(Config Mode). Needs transmitter firmware with the board-test commands.

| Check | How |
| --- | --- |
| M0 answers on USB | `PING`. If the M0 is on USB but silent in Config Mode, it is waiting for the ESP32 at power-up |
| Firmware | `INFO` has `board_test` |
| ESP32 to M0 link | the role the ESP32 reported over the UART |
| FRAM | `SELFTEST storage=fram` |
| LoRa radio chip | `SELFTEST` runs `rf95.init()` and puts the radio to sleep; nothing is transmitted |
| Display | `SELFTEST` writes BOARD TEST; the person confirms |
| Speaker | plays the five-minute alarm; the person confirms |
| Sticks | `IO` raw ADC; each stick must sweep 60% of 0-1023. Endpoints short of the rails are a warning; a throttle whose bottom maps above 1060 us fails (it would lock at power-up) |
| Buttons | `IO` button bits; each of the 9 buttons must be pressed and released. A button down at the start is reported as stuck |
| Bluetooth | restart in simulator mode (Ch5 held); the computer scans for "Altitude RC Tx" |
| Radio transmits | optional: any receiver on USB counts the Tx's packets |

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
firmware (parameters and calibrations are kept) and to put the flight
firmware back at the end. The sensor checks come from `fc_board_test.py`.

| Check | How |
| --- | --- |
| IMU, baro, compass, I2C, GPS detected | factory-test STATUSTEXT and SYS_STATUS (see `fc_board_test.py`) |
| Onboard receiver radio, SBUS link | the unbound receiver's SBUS test pattern, or `SBUSTEST` over the receiver's USB |
| GPS 3D fix | waits for a fix with the board under the sky |
| RC channels | a bound transmitter: CH1-4 must sweep, CH5/CH6 must toggle |
| Arming button | an arm attempt (or the refusal message) after the person holds ARM |
| Health LEDs | the person marks IMU, BARO, MAG, GPS and PWR |

## Tests

`python3 test_board_test.py` runs the app against simulated boards.
