# Altitude Unknown RC Airplane software

Source for the apps and firmware Altitude Unknown publishes for ASCEND UAS teams:

- **Altitude Unknown RC Configurator** (`fram_gui_models.py`): sets up
  transmitter models and instructor/student radios, and updates firmware on the
  transmitter, the receiver and the ASCEND flight controller, including a newly
  built flight controller with a blank chip.
- **ASCEND Flight Control** (`ascend_flight_control/`): the ground station for
  the ASCEND flight controller, with the RC Configurator built in.
- **Transmitter firmware**: `PCB/TxV3/TxV3_Full_M0` (SAMD21 M0) and
  `PCB/TxV3/TxV3_Buddy_ESP32` (ESP32-C3).
- **Receiver firmware**: `rx_firmware` (Receiver V4 and the ASCEND flight
  controller's built-in receiver) and `rx_pixhawk_crsf` (CRSF output).
- **Hardware**: the Transmitter V3 and Receiver V4 schematics in `hardware/`.
- **Flight controller images**: `flight_controller_firmware/`, ArduPlane and
  its bootloader for the ASCEND FC, built from
  [Altitude Unknown's ArduPilot fork](https://github.com/mwalach76/ardupilot).

## Download

Most people should download the apps rather than build them:

- RC Configurator: [latest release](https://github.com/Altitude-Unknown/RC-Airplane/releases/latest)
- ASCEND Flight Control (beta): see the
  [ascendflight.org Software page](https://ascendflight.org/software/)

How-to guides are on [ascendflight.org](https://ascendflight.org/software/).
The operating manual for the transmitter, receiver and configurator is
[MANUAL.md](MANUAL.md).

## Run from source

Python 3.12 with tkinter:

```bash
python -m pip install -r requirements.txt
python fram_gui_models.py                              # RC Configurator
python ascend_flight_control/ascend_flight_control.py  # ASCEND Flight Control
```

## Tests

```bash
python -m unittest test_mode_rates test_gui_model_codec test_gui_aircraft_codec \
  test_button_channels test_bind_trim_save test_tx_buzzer test_firmware_updater test_stm32_dfu
```

Some tests compile firmware code on the host and need a C++ compiler (`c++`).

## Releases

Releases are built by GitHub Actions for macOS (Apple silicon), Windows x64
and Raspberry Pi ARM64. One tag, `transmitter-gui-v<version>`, builds and
publishes the RC Configurator, ASCEND Flight Control and the ASCEND Board
Test, the transmitter and receiver firmware, and the flight controller images
(`.github/workflows/transmitter-gui-release.yml`). Set the same version in
`ascend_flight_control/version.py` and `board_test/__init__.py` first; the
release checks them against the tag. Notes come from `RELEASE_NOTES.md`. The
release is the repository's **latest**, which the configurator's firmware
updater reads.

## License

Software and firmware: MIT ([LICENSE](LICENSE)). Hardware designs:
CERN-OHL-P-2.0 ([LICENSE-HARDWARE](LICENSE-HARDWARE)). The ArduPilot flight
controller images and the PX4-based uploader keep their own licenses; see
[LICENSING.md](LICENSING.md).
