# RC Airplane System Manual

Living manual for the Altitude Unknown RC transmitter, receiver, and configurator GUI.

Last updated: 2026-11-19

This manual describes release `transmitter-gui-v2026.11.19.1`.
[Download the configurator and matching firmware](https://github.com/Altitude-Unknown/RC-Airplane/releases/tag/transmitter-gui-v2026.11.19.1).
V-tail controls have passed the pilot's bench and flight tests. Elevon mixing
has automated tests but has not yet been tested on an airplane.
The [BOREALIS V2](#borealis-v2-arduplane-operation) and
[ASCEND FC Rev.2](#ascend-flight-controller-rev2) sections describe flying
through an ArduPlane flight controller; they do not change the standalone
receiver's operating instructions.

Changes since 2026.09.14, in order (details under
[Release history](#release-history)):

- **2026.09.22:** D10/Channel 5 and D7/Channel 6 button channels (momentary or
  toggle), per-model trainer assignment, and receiver CH5/CH6 outputs on
  D21/SCL and D20/SDA. See [button-channel setup](BUTTON_CHANNELS.md).
- **2026.10.19:** optional CH5 mode-linked surface rates and the Speaker Test tab.
- **2026.11.01:** one receiver firmware (v7) for the Rx V4 and the ASCEND
  flight controller's built-in receiver, with SBUS output; flight controller
  updates from the configurator.
- **2026.11.09:** ASCEND FC Rev.2 firmware with its sensor orientation built in
  (`AHRS_ORIENTATION=0`).

## Contents

- [System Overview](#system-overview)
- [Hardware Targets](#hardware-targets)
- [PCB Schematics](#pcb-schematics)
- [Transmitter](#transmitter)
- [Aircraft Type And Control Mixing](#aircraft-type-and-control-mixing)
- [Receiver](#receiver)
- [Desktop Transmitter Configurator](#desktop-transmitter-configurator)
- [ASCEND Flight Control](#ascend-flight-control)
- [Known Good Fallback Points](#known-good-fallback-points)
- [BOREALIS V2 ArduPlane Operation](#borealis-v2-arduplane-operation)
- [ASCEND Flight Controller Rev.2](#ascend-flight-controller-rev2)
- [ASCEND Board Test App](#ascend-board-test-app)
- [Troubleshooting](#troubleshooting)
- [Maintenance Notes](#maintenance-notes)

## System Overview

The RC airplane system contains these components:

- **Transmitter V3 M0 firmware:** `PCB/TxV3/TxV3_Full_M0/TxV3_Full_M0.ino`
- **Transmitter V3 buddy firmware:** `PCB/TxV3/TxV3_Buddy_ESP32/TxV3_Buddy_ESP32.ino`
- **Receiver firmware:** `rx_firmware/rx_firmware.ino`
- **Desktop configurator GUI:** `fram_gui_models.py`
- **Flight controller images (ArduPlane):** `flight_controller_firmware/<board>/arduplane.apj`

The master transmitter sends LoRa control packets to the receiver. A student
transmitter sends controls to the master over ESP-NOW; only the master M0 is
allowed to initialize LoRa. The receiver drives throttle, aileron, elevator,
and rudder outputs, plus the optional CH5 and CH6 outputs, and sends the same
controls as SBUS to a flight controller. Model setup data uses external FRAM
when installed and the M0 internal-flash fallback otherwise. The desktop GUI
edits the complete model; the OLED setup menu edits reverse, rate, and expo
for RUD, AIL, and ELE only.

## Hardware Targets

Use the target that matches the processor:

| Processor / sketch | Arduino target |
| --- | --- |
| V3 M0, `PCB/TxV3/TxV3_Full_M0` | `adafruit:samd:adafruit_feather_m0_express` with the release USB identity flags |
| V3 ESP32-C3, `PCB/TxV3/TxV3_Buddy_ESP32` | `esp32:esp32:esp32c3`, `CDCOnBoot=cdc` |
| Receiver, `rx_firmware` | `adafruit:samd:adafruit_feather_m0` |

The locally installed `AltitudeUnknown:samd:altitude_rc_tx_m0` definition is an
alternative V3 M0 target. The release workflow uses the Adafruit Express target
with explicit USB identity flags; see [Transmitter Firmware Flashing](#transmitter-firmware-flashing).
Published V3 M0 images use `TxV3_Full_M0`, not the legacy transmitter sketch.

Use `arduino-cli board list` to identify connected ports. Port names vary by
computer and OS; do not assume `/dev/cu.usbmodem1101` always identifies the same
board. The M0 and ESP USB connectors belong to different processors.

## Transmitter

### Transmitter Pinout

| Function | Pin | Notes |
| --- | --- | --- |
| LoRa CS | D8 | RFM95 chip select |
| LoRa IRQ | D3 | RFM95 interrupt |
| LoRa RST | D4 | RFM95 reset |
| Bind button | D9 | Hold at boot for bind mode |
| AUX / trainer | D10 | Channel 5 button or trainer handoff, set per model; hold alone at boot for Simulator mode |
| AUX 2 | D7 | Optional Channel 6 button, set per model |
| ESC override / aileron-right trim | D5 | Hold at boot for ESC calibration override |
| Throttle gimbal | A3 | Analog input |
| Aileron gimbal | A1 | Analog input |
| Elevator gimbal | A2 | Analog input |
| Rudder gimbal | A0 | Analog input |
| Rudder trim left | A4 | Physical trim |
| Rudder trim right | D12 | Physical trim |
| Aileron trim left | D1 | Physical trim |
| Aileron trim right | D5 | Physical trim |
| Elevator trim down | D2 | Physical trim |
| Elevator trim up | D0 | Physical trim |
| OLED I2C address | `0x3D` | Setup menu display |
| Buzzer | D11 | Throttle timer alarm |

### Transmitter Boot Modes

| Mode | How to Enter | Behavior |
| --- | --- | --- |
| Normal | Power up with throttle low | Sends RC control packets |
| Safety lock | Power up with throttle high | Sends nothing until reset with throttle low; LED fast-blinks and a two-note warning repeats every 2 s |
| ESC calibration override | Power up with throttle high and hold D5 / aileron-right trim | Sends throttle immediately for intentional ESC calibration |
| Bind mode | Hold D9 low at boot | Repeatedly sends bind packets |
| USB config mode | Hold both D9 and D5 low at boot | No LoRa transmit; desktop GUI can read/write model storage |
| OLED setup mode | Hold both rudder trims at boot | No LoRa transmit; setup menu shown on OLED |
| Simulator mode | Hold AUX/trainer by itself at boot | No LoRa or trainer forwarding; USB and BLE HID gamepads active |

### Normal Transmitter Operation

1. Set throttle low.
2. Power on transmitter.
3. Confirm LED goes solid.
4. Power on receiver.
5. Move controls and verify surfaces.

If the LED fast-blinks after boot **and a falling two-note warning repeats
every 2 seconds**, the transmitter is in throttle safety lock. Lower throttle
and reset.

If the LED gives **two short flashes, then a pause**, repeating, with no tone,
the LoRa radio (RFM95) did not start. The transmitter stops there, in normal
and bind mode alike, so it cannot bind or fly. USB config mode still works
because it never starts the radio. This is a
hardware fault: check the RFM95 joints (SCK, MISO, MOSI, CS D8, RST D4,
DIO0 D3, 3.3 V and GND) and look for a short on the M0. Older firmware showed
a fast blink for this too, the same as the throttle lock.

### Physical Trims

Physical trims update the active model subtrim in the selected radio storage
(external FRAM or internal flash) when a model is loaded. Rudder, aileron, and
elevator have trims. Throttle has no trim. Each press-and-release changes the
stored trim by 5 µs, limited to −500 through +500 µs. Holding a button does not
repeat the trim. With mixed surfaces, trim follows the logical control axis as
described in [Aircraft Type And Control Mixing](#aircraft-type-and-control-mixing).
Without a loaded model, trims are temporary and reset at power-off.
When this radio drives an ArduPlane FC, changing these trims also changes the
FC's received input centers; follow [the ArduPlane trim procedure](#aircraft-trim-and-fbwa).

Trim pins:

- Rudder left/right: `A4`, `D12`
- Aileron left/right: `D1`, `D5`
- Elevator down/up: `D2`, `D0`

### OLED Setup Menu

Enter setup mode by holding both rudder trim buttons while powering on.

In setup mode:

- LoRa is not initialized.
- No RC packets are sent.
- Throttle cannot be edited.

Controls:

| Buttons | Action |
| --- | --- |
| Rudder trims | Select channel: RUD, AIL, ELE |
| Elevator trims | Select setting: REVERSE, RATE, EXPO |
| Aileron trims | Change selected value |

Changes are saved to the active radio storage immediately. Aircraft type,
V-tail rudder-input reversal, endpoints, and aileron-to-rudder mixing are edited
in the desktop configurator.

### Instructor / Student Operation

The V3 radios use persistent roles stored by the local ESP32-C3. The recorded
assignment for the two project radios is:

| ESP MAC | Role |
| --- | --- |
| `80:F1:B2:F0:1A:E8` | Instructor / Master |
| `80:F1:B2:F0:1A:D0` | Student |

Other radios have different MAC addresses; read the connected radio's identity
in the configurator before assigning its role.

Normal trainer operation (the master's model must assign D10 to the trainer;
see [button-channel setup](BUTTON_CHANNELS.md)):

1. Power the student transmitter.
2. Power the master with throttle low.
3. Press and release AUX on the master to grant student control.
4. Press and release AUX again to take control back.
5. Moving a master stick sufficiently from its handoff position takes control back.
6. Student link loss also returns authority to the master.

The ESP requires a fresh M0 `FLIGHT` heartbeat before sending or forwarding
trainer controls. Role changes are accepted only while the M0 reports Config,
Simulator, or Setup mode.

### Aileron-to-Rudder Mixing

This setting is saved per model. Enable **Mix aileron into rudder** and set
**Rudder amount** from −100% to +100%. Changing the sign reverses the added
rudder contribution; it does not reverse the physical rudder stick.

The mix follows the configured AIL output reversal and is added to rudder
stick input, then clamped before rudder rate and expo. Aircraft mixing follows.
For V-tail, **Reverse rudder input** reverses both the rudder-stick and the
aileron-to-rudder contributions. Therefore a sign that works for one model may
need reversing on another. Judge the direction from the airplane's movement.

For initial surface setup, leave this option off. Once elevator and rudder
stick directions are correct, enable a small amount and check the direction.
For example, changing −50% to +50% reverses coordinated rudder while retaining
the established elevator and rudder-stick directions. Save and restart in
flight mode after editing.

### Throttle Timer / Buzzer Alarm

The transmitter includes a throttle-on timer to help estimate flight time without adding telemetry lag.

Behavior:

- Timer counts only while commanded throttle is above `1080us`.
- Timer pauses when throttle is pulled back to idle.
- First alarm: 5 minutes of accumulated throttle-on time.
- Follow-up alarm: every 1 additional throttle-on minute.
- The 5-minute alarm pattern is different from the 1-minute reminder pattern.
- Buzzer logic is non-blocking and does not use `delay()` in the flight loop.

The timer is based on commanded throttle above 1080 us, not measured flight
time or battery voltage. It pauses at idle and resets each TX power-up.
Normal radio operation on the master runs the timer; USB
Config/Simulator, setup, bind and Student-only operation do not count it.

The current V3 M0 flight firmware does not implement a low-battery voltage
alarm. The timer is a separate reminder, and receiver battery telemetry is
not available. A TX battery alarm would need verified voltage sensing and
thresholds before being implemented.

#### Test the buzzer without waiting five minutes

Transmitter M0 firmware from release 2026.10.19 or later includes a bounded
USB Config Mode test using the actual flight warning patterns on the PCB's D11
buzzer driver. It does not change stored models or timer thresholds. The
older D0 loudness-test sketch is not the original PCB buzzer connection and
should not be used for this assembled transmitter.

1. Power off the aircraft and close other apps using the TX serial port.
2. Restart the USB-connected transmitter while holding Bind plus aileron-right
   trim, then release both to enter Config Mode. This mode does not transmit
   LoRa controls.
3. Open the configurator, connect to the TX M0, and select **Speaker Test**.
   Play the five-minute alarm or one-minute reminder; **Stop sound** ends playback
   early. Older firmware without test support requires a TX firmware update.
   Alternatively, run `python3 tools/test_tx_buzzer.py` with the GUI disconnected.
   Confirm audibility by listening; command acceptance alone does not prove sound.
4. Restart the transmitter normally with throttle down before radio use.

For maintenance, Config Mode also accepts `BEEP FIVE_MIN`, `BEEP ONE_MIN`,
`BEEP STATUS` and `BEEP STOP`. The test reuses the non-blocking player and
does not advance the flight timer or write model storage. `BEEP STATUS` shows
pin 11, first alarm 300000 ms, repeat 60000 ms, and throttle threshold 1080 us.

If the test completes but there is no sound, check the V3 buzzer supply path
with battery and USB disconnected. R19 is the series resistor between +3V3
and the buzzer; an unpopulated R19 leaves that path open. The build notes
specify a 100-ohm resistor. On 2026-10-18 the current transmitter was confirmed
to have R19 missing, explaining the silent test despite battery power being
on. Fit the resistor and repeat the audible test before relying on reminders;
audible operation was confirmed on 2026-10-19 after fitting 100 ohms, through
both the command-line test and the Speaker Test tab.

### Transmitter Firmware Flashing

For routine updates, use the configurator's **Firmware Update** tab. For source
builds, run from the repository root. The V3 M0 release command is:

```bash
arduino-cli compile --output-dir firmware-build/samd \
  --fqbn adafruit:samd:adafruit_feather_m0_express \
  --build-property 'build.usb_product="Altitude RC TX M0"' \
  --build-property 'build.usb_manufacturer="Altitude Unknown"' \
  --build-property build.vid=0x03EB \
  --build-property build.pid=0x2402 \
  --build-property 'build.extra_flags=-D__SAMD21G18A__ -DARDUINO_SAMD_FEATHER_M0 -DARDUINO_SAMD_ZERO -DARM_MATH_CM0PLUS -DALTITUDE_RC_TX_M0 {build.usb_flags}' \
  PCB/TxV3/TxV3_Full_M0
```

The release workflow pins Adafruit SAMD core 1.7.10 and ESP32 core 3.3.10;
its complete build/package steps are in
[the release workflow](.github/workflows/transmitter-gui-release.yml).

Compile the V3 ESP32-C3 with USB CDC enabled:

```bash
arduino-cli compile --fqbn esp32:esp32:esp32c3 --board-options CDCOnBoot=cdc "PCB/TxV3/TxV3_Buddy_ESP32"
```

Both processors on both transmitters must run matching current firmware for
single-cable role assignment and the mode interlock. ESP uploads retain the
role in NVS. Export important models before M0 flashing when internal-flash
storage is in use.

## Aircraft Type And Control Mixing

In the Models editor, select **Aircraft Type**, save the model, and make it the
active model before restarting the transmitter in flight mode. Use configurator
and transmitter M0 firmware from `transmitter-gui-v2026.09.14` or later. Older
firmware ignores aircraft type; older configurators erase these new settings
when saving a model. Restart an already-open older GUI after updating.
The selection is saved per model and included in JSON exports. Existing models
and older JSON files default to Conventional / T-tail.

| Aircraft type | Receiver output connections | Mixing |
| --- | --- | --- |
| Conventional / T-tail | RUD: rudder; AIL: aileron; ELE: elevator | Separate controls |
| V-tail (ruddervators) | RUD: first ruddervator; ELE: second ruddervator; AIL: aileron | RUD = elevator + rudder; ELE = elevator − rudder |
| Flying wing (elevons) | AIL: first elevon; ELE: second elevon | AIL = elevator + aileron; ELE = elevator − aileron |

These equations describe normalized commands before output reversal and travel
mapping, not a universal left/right servo installation. Identify the receiver
socket labels instead of relying on connector position.

Throttle is unchanged. Flying wings retain an independent RUD output if needed.
Each shaped axis is added at full weight; combined commands are clipped to the
configured output travel. Rates and expo apply to the logical stick axes before
mixing. **High Rates Active** overrides all four stored rates to 100%; expo
remains active. For mixed surfaces, subtrim and physical trim follow those axes (500 µs
is one normalized unit), so elevator trim moves both surfaces together.
Reverse and endpoints apply to each physical output after mixing. Set servo
neutral mechanically, then adjust endpoints to set individual output midpoint and travel. Unequal
endpoint changes also move the midpoint; recheck both neutral and full travel.
Optional aileron-to-rudder mixing is applied before aircraft mixing.

With the motor disabled, verify both surfaces respond correctly to pitch and
yaw/roll commands before flying. Servo installation determines the necessary
output reversal and which surface uses the first versus second output. Check
combined full-stick travel for binding as well as single-axis commands.

### Correct elevator response but reversed V-tail rudder response

Keep the servo connections and output reversal settings that give correct
pitch movement. Enable **Reverse rudder input (V-tail only)** and save the model,
then restart in flight mode. This reverses the yaw contribution (including yaw
trim and optional aileron-to-rudder mix) without reversing pitch. It requires
updated transmitter firmware and is ignored for other aircraft types.

### First Setup And Direction Checks

1. Disable motor power or remove the propeller. Export the existing model.
2. Select the aircraft type and turn off aileron-to-rudder mixing initially.
3. Connect V-tail servos to RUD and ELE, or elevons to AIL and ELE.
4. Check neutral trim and endpoints; start with modest rates and travel.
5. Move only the elevator stick. Set each participating output's **Reverse**
   value so both surfaces produce the intended pitch response.
6. For V-tail, move only the rudder stick. If yaw is backward but pitch is
   correct, toggle **Reverse rudder input (V-tail only)**. Keep the connections
   and output reversals that gave correct pitch. Cable swapping is not a
   reliable substitute across different servo installations.
7. For elevons, check roll separately. There is no independent roll-input
   reversal option in this release; establish the appropriate output assignment
   and reversals for the installation and repeat the pitch check.
8. Save with **Save To Radio**, use **Set Active** if necessary, and restart in
   flight mode. Repeat the checks after every change.
9. If desired, enable aileron-to-rudder mixing and choose its sign from the
   resulting yaw direction. Check combined full-stick travel for binding.

V-tail rudder-input reversal also reverses the yaw-trim contribution, so recheck
neutral trim after changing it. Neither that option nor aileron-to-rudder mix
sign changes the elevator contribution.

## Receiver

### Receiver Pinout

| Function | Pin | Notes |
| --- | --- | --- |
| LoRa CS | D8 | RFM95 chip select |
| LoRa IRQ | D3 | RFM95 interrupt |
| LoRa RST | D4 | RFM95 reset |
| Bind button | D10 | Hold low at boot for bind mode |
| Bind plug | D20 / SDA | Short to ground at boot for bind mode |
| Throttle output | A0 | Servo/ESC pulse |
| Aileron output | A1 | Servo pulse |
| Elevator output | A2 | Servo pulse |
| Rudder output | A3 | Servo pulse |
| Channel 5 output | D21 / SCL | Servo pulse from the transmitter's CH5 button |
| Channel 6 output | D20 / SDA | Servo pulse from the CH6 button; stays an input for the whole power cycle if the bind plug is fitted at boot |
| Battery monitor | A4 | Disabled unless voltage divider is fitted |
| SBUS output | PB22 (J1 pin 3, TXD) | To a flight controller RC input; see below |

### One Receiver Firmware For Rx V4 And The ASCEND Flight Controller

The same receiver firmware always does both jobs:

- **Rx V4 standalone:** drives the servo/ESC outputs above directly, with the
  receiver's own arming and staged failsafe.
- **ASCEND flight controller:** the built-in receiver sends SBUS on PB22, which
  the board wires to the STM32's RC input (USART6 RX, PC7). Its servo pins
  are not connected to anything on that board, so their pulses are harmless.

SBUS is non-inverted 3.3 V, 100000 baud, 8E2, at 100 Hz, in ArduPlane input
order: roll, pitch, throttle, yaw, CH5, CH6. It carries the raw transmitter
sticks, not the receiver's own arming or failsafe outputs, because ArduPlane
does its own arming. SBUS stops 300 ms after the last accepted packet, and
in bind mode, so ArduPlane detects radio loss and runs its own RC failsafe.
The flight controller firmware must accept non-inverted SBUS (the BOREALIS and
ASCEND ArduPilot boards do). Set `SERIAL2_PROTOCOL=23`; it is the default on
the ASCEND FC Rev.2.

The receiver's `STATUS` USB reply ends with
`firmware=rx-v9-pwm-sbus sbus=PB22 sbusFrames=<count> out=<thr>,<ail>,<ele>,<rud>,<ch5>,<ch6>`.

**Board-test pattern (rx firmware v8 and later).** An **unbound** receiver
(a new board, or one whose firmware was just updated, which clears the bind)
sends a fixed SBUS pattern so that a new ASCEND flight controller can be
checked without a transmitter (see [Board Test](#board-test-for-newly-built-boards)).
It stops for good once the receiver is bound. The pattern can't arm the
flight controller: throttle (CH3) is 900 µs, below ArduPlane's throttle
failsafe level (`THR_FS_VALUE` 950), so ArduPlane stays in radio failsafe and
reports "PreArm: Radio failsafe on". CH5–CH7 stay low, so it never selects
AUTO or sends a trim-save. CH8 reports the LoRa radio: 1800 µs if the RFM95W
answered at startup, 1200 µs if it did not.

| Channel | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| µs | 1300 | 1700 | 900 | 1600 | 1050 | 1100 | 1150 | 1800 / 1200 |

The USB command `SBUSTEST` sends the same pattern for 3 s on demand (for a
receiver that is already bound); it is refused while a transmitter link is
live or the receiver is armed.

### Receiver LED Meanings

| LED Pattern | Meaning |
| --- | --- |
| Solid | Armed / outputs active |
| Slow blink | Locked or disarmed |
| Fast blink | RF stale / link lost |
| Bind blink | Bind mode waiting |

### Receiver Bind Mode

The receiver must have an explicitly stored, nonzero bind code before it will
accept control packets. An unbound receiver remains disarmed in failsafe even
if valid packets are present on the correct LoRa channel.

Use this sequence:

1. Turn off both transmitter and receiver and remove the propeller.
2. Hold the receiver Bind button (D10) while powering or resetting the receiver.
3. Release the receiver Bind button after it enters bind mode.
4. Hold the transmitter Bind button (D9) while powering or resetting the
   transmitter.
5. Wait for the receiver's bind confirmation. It stores the transmitted bind
   code in flash and exits bind mode.
6. Release the transmitter Bind button.
7. Restart the transmitter normally with throttle low. Power-cycle the receiver
   as well if its normal armed/linked indication does not appear.
8. Verify all surfaces, throttle safety, and failsafe behavior before flight.

Changing the active model's bind code in the configurator does not update an
already-bound receiver. Save the new code to the transmitter, restart it, and
repeat the complete bind sequence above for every receiver that should accept
that model.

Flashing receiver firmware can clear its stored bind code. Treat a freshly
flashed receiver as unbound and bind it again before testing controls.

#### Binding With A D20/SDA Bind Plug

This method avoids holding the receiver's D10 button while connecting the
aircraft battery:

1. Turn off the transmitter and receiver and remove the propeller.
2. Connect a bind plug between D20/SDA and ground. Never short 3.3 V or 5 V to
   ground.
3. Power the receiver. It detects the grounded D20/SDA pin at startup and enters
   bind mode.
4. Start the transmitter while holding its Bind button (D9).
5. Wait for the receiver's bind confirmation, then release the transmitter
   Bind button.
6. Turn off the receiver. The bind-plug startup intentionally cannot transition
   into flight during the same power cycle.
7. Remove the bind plug and restart the transmitter and receiver normally.
8. Verify rudder direction, every other surface, throttle safety, and failsafe
   before flight.

For electrical safety, receiver firmware latches bind-plug mode at boot and
keeps D20/SDA as a high-impedance input for that entire power cycle. After
storing the bind code, the receiver remains disarmed and rejects normal control
packets until it is restarted without the plug. The original D10 receiver Bind
button remains supported.

### Arming And Failsafe

The receiver requires packets no older than 150 ms and commanded throttle at
or below 1060 µs for 300 ms before normal arming. Control surfaces can still
move while throttle is disarmed; the LED alone does not prove every output is
working.

Failsafe behavior:

- No stored bind code: reject all normal control packets, remain disarmed, and
  hold failsafe outputs.
- Wrong bind code: reject the packet and remain in the existing failsafe/link
  state.
- While armed, up to 1 second without accepted packets: retain the last commands.
- Between 1 and 1.2 seconds: show lost-link status while retaining outputs.
- Beyond 1.2 seconds: disarm and force throttle to 1000 µs.
- Beyond 3 seconds: command RUD, AIL, and ELE to 1500 µs.
- Rearming requires fresh matching packets and low throttle again.

The 1500 µs failsafe positions are fixed receiver values, not the model's
trimmed neutrals or endpoint midpoints. Verify the resulting surface positions
on mixed aircraft. These timings describe normal operation, not intentional
ESC calibration override.

The receiver directly outputs servo pulses in software. Avoid adding blocking code to the receiver loop.
The one deliberate exception is the SBUS frame: its 25 bytes (about 3 ms) are
written back to back, outside the servo frame, because ArduPilot discards an
SBUS frame with a 2 ms gap inside it and the servo pulses disable interrupts
for up to 2 ms each.

### Receiver Battery Monitor

The receiver has disabled battery monitor code on `A4`.

Do not enable it unless the PCB has a proper voltage divider. Current values in firmware assume:

- Top resistor: `10k`
- Bottom resistor: `1k`

Battery telemetry back to the transmitter is not currently implemented. The control link is currently one-way.

### Receiver Firmware Flashing

Compile:

```bash
arduino-cli compile --fqbn adafruit:samd:adafruit_feather_m0 "rx_firmware"
```

Upload:

```bash
arduino-cli upload -p /dev/cu.usbmodem1101 --fqbn adafruit:samd:adafruit_feather_m0 "rx_firmware"
```

## Desktop Transmitter Configurator

Main file:

```text
fram_gui_models.py
```

Purpose:

- Read and write model slots in external FRAM or M0 internal flash.
- Edit model name, bind code, rates, expo, subtrim, endpoints, and reverse flags.
- Select conventional, V-tail, or elevon mixing per model.
- Reverse V-tail rudder input independently of elevator.
- Configure per-model aileron-to-rudder mixing.
- Assign the D10 and D7 buttons (Channel 5, Channel 6, or trainer) and the
  optional CH5 mode-linked rates.
- Play the flight-timer alarms from the **Speaker Test** tab.
- Download and flash released transmitter, receiver, and ArduPlane flight
  controller firmware.
- Read and assign the V3 Instructor / Student role through the ESP USB port.
- Set active model.
- Import/export model JSON files.

### Running The GUI

Packaged apps are available for macOS ARM64, Windows x64, and Raspberry Pi OS
ARM64 from the release link above. The macOS package is signed and notarized.
For source execution:

Install dependencies:

```bash
cd "RC-Airplane"
python3 -m pip install -r requirements.txt
```

Run:

```bash
python3 fram_gui_models.py
```

### Connecting The GUI

1. Put transmitter into USB config mode by holding both D9 and D5 low at boot.
2. Launch GUI.
3. Select serial port.
4. Click Connect.
5. Select a model slot and click **Load From Radio**.
6. Edit its fields; double-click channel names or table values to edit them.
7. Click **Save To Radio**. This saves the selected slot but does not make it active.
8. Click **Set Active** to choose the flight model. The active slot has a `*`.
9. Disconnect and restart in normal flight mode to use the saved model.

The connection status identifies the active storage backend as `fram` or
`internal flash`.

### Model Fields And Backups

The table displays **Throttle, Aileron, Elevator, Rudder**. Internal channel
numbers are **0=RUD, 1=AIL, 2=ELE, 3=THR**. Changing a channel name changes its
label only; it does not remap a receiver output. Custom labels are stored on
the computer and included in JSON exports.

| Field | Meaning |
| --- | --- |
| Rate | 0–100% control-axis response for rudder, aileron and elevator; applies unless High Rates Active is checked. Throttle has none: the GUI shows — and always saves 100% |
| Expo | −100–100% for rudder, aileron and elevator; positive values soften response around center. Throttle always saves 0 |
| Subtrim | −500–500 µs; mixed-axis behavior is described in the aircraft section |
| Endpoints | Output minimum/maximum; use 1000–2000 µs with the production receiver and keep minimum below maximum |
| Reverse | Reverses the output's control direction; for mixed surfaces it applies after mixing |
| High Rates Active | Overrides all four rates to 100% |
| DR Switch | Stored field; the production flight loop does not implement a physical dual-rate switch |
| New Bind | Generates a new model bind code; save and rebind its receiver afterward |

**Default Trainer model:** connecting to a transmitter whose model storage has
no models adds a **Trainer** model in slot 0 and makes it active: random bind
code (1–32767), expo 40% on rudder, aileron and elevator, aileron rate 30%,
**D10** set to **Channel 5 — Toggle**, **D7** to **Channel 6 — Toggle**, and
**FBWA at CH5 low — full surface rates** (the flight-tested ASCEND FC setup in
[ASCEND FC Rev.2](#ascend-flight-controller-rev2)); everything else at the defaults.
**New** models get the same button setup. A Student radio, or M0 firmware
too old for button channels, gets the model without it (D10 on Trainer).
For buddy-box training, set the instructor's D10 back to **Trainer**.
Existing models are never changed.

**Endpoint compatibility:** the GUI currently permits 800–2200 µs, but the
production receiver accepts only 1000–2000 µs on every channel. If even one
command is outside that receiver range, it rejects the entire packet. Keep
all output endpoints within 1000–2000 µs for this release; a wider GUI range
does not mean the receiver supports wider pulses.

**Export Model (.json)** reads the saved radio slot, not unsaved editor values.
Save first, then export each model you need to back up. **Import Model (.json)**
writes directly into the selected slot, including its bind code; choose the
slot carefully and load it afterward to inspect the result. Import does not
select the active flight model. Older JSON files default to conventional
with V-tail rudder-input reversal off.

### Updating transmitter or receiver firmware from the configurator

Open **Firmware Update** in **Altitude Unknown RC Configurator** and click
**Check GitHub**. The configurator reads the
latest release's firmware manifest and verifies each downloaded image with its
published SHA-256 checksum. Choose **Transmitter — both processors** after a
transmitter firmware/protocol change so the SAMD21 and ESP32-C3 remain
compatible. **Transmitter M0 only** and **Transmitter ESP32-C3 only** update
one processor; use them only when the release notes say the other processor
is unchanged (for example, aircraft mixing and mode-linked rates run on the
M0 alone). Choose **Receiver** to update Receiver V4 or the
receiver built into the ASCEND flight controller (it has its own USB
connector). Choose **Flight controller (ArduPlane)** to update the flight
controller itself.

The updater supports Altitude Unknown Transmitter V3 and Receiver V4 hardware.
It downloads these release assets automatically:

- `altitude-unknown-tx-v3-samd21.uf2` for the transmitter M0.
- `altitude-unknown-tx-v3-esp32c3.bin` for the ESP32-C3.
- `altitude-unknown-rx-v4-samd21.uf2` for the receiver M0.
- `altitude-unknown-rx-v4-samd21.bin` for receiver BOSSA fallback.
- `altitude-unknown-fc-<board>-arduplane.apj` for each supported flight
  controller (currently `ascendfcrev2`).
- `transmitter-firmware-manifest.json` containing the expected SHA-256 values.

The official desktop builds include the ESP flashing tool and a trusted TLS CA
bundle; the user does not need Arduino IDE, Arduino CLI, or a separate Python
installation to perform an update.

For a transmitter M0 update, select its USB port. The configurator requests
bootloader mode automatically, detects the UF2 drive, and copies the verified
firmware. A new board that has only had its bootloader installed (no
firmware yet) already shows its `RCTXBOOT` drive; from 2026.11.19 the
configurator flashes that drive directly, so no other sketch is needed first. For a receiver update, select its USB port. Newer receivers mount an
`RCRXBOOT` UF2 volume and receive the verified receiver UF2 directly. Original
Receiver V4 boards retain their 2016 SAM-BA bootloader; if UF2 is not detected,
the configurator automatically falls back to its bundled BOSSA programmer and
the verified serial image. Current receiver firmware accepts an exact guarded
bootloader request and forces outputs safe before resetting. This also works
when USB-only power leaves the LoRa hardware unavailable. Double-tap RESET is
only a recovery fallback. The Firmware Update tab is vertically scrollable so
the flash button remains reachable on smaller or scaled displays. For the
ESP32-C3 stage, connect the small **ESP** USB
connector, select its serial port, and follow the prompt. If automatic ESP
bootloader entry fails, hold BOOT, tap RESET, release BOOT, and retry.

#### Flashing a firmware file from this computer

Under **Firmware source**, choose **Local file on this computer** to flash a
build you already have, for example one you compiled yourself or an older
release asset. **Latest GitHub release** remains the default and is unchanged.
A local file holds one processor's firmware, so select a single processor
(**Transmitter — both processors** is not available in this mode), then click
**Choose File…**:

| Processor | File |
|---|---|
| Transmitter M0 | `.uf2` |
| Transmitter ESP32-C3 | merged `.bin` (bootloader + partition table + app, written at 0x0) |
| Receiver | `.uf2` for the UF2 bootloader, or the raw `.bin` for an original SAM-BA Receiver V4 |
| Flight controller | ArduPilot `.apj` |

Before anything is written, the configurator checks that the file suits that
processor. It rejects UF2 files for another chip family or any that would write
the SAMD21 bootloader area. It rejects ESP images built for another chip and
application-only ESP `.bin` files without a partition table. It rejects
receiver `.bin` files that are not linked at 0x2000. For a flight controller,
the board ID inside the `.apj` must match the board's own bootloader, as it
must for releases. The confirmation shows the file name and its full SHA-256.
The file is read again just before flashing and refused if it has changed.
Local files have no release checksum to compare against, so use only builds
you trust. The configurator never deletes a local file.

After flashing a local transmitter build, read back the active model and check
its rate selector (`ch5_rate_mode`), CRC, subtrims and mode mapping, exactly as
after a release update.

Receiver firmware older than the automatic-update bridge may require one final
manual-reset/Arduino upload. Later receiver updates can then be completed from
the configurator without reaching the RESET button.

For a flight controller update, connect the flight controller's own USB port
and select it under **Flight controller USB port**; only ArduPilot devices are
listed. The configurator asks ArduPlane to restart into its bootloader, reads
the board ID the bootloader reports, and writes only the image built for that
board, so firmware for another board (for example BOREALIS V2, whose output
order is reversed) is never written. ArduPlane keeps its parameters and
calibrations across the update, but a parameter whose meaning changes between
images must be changed by hand (see
[ASCEND FC Rev.2 firmware](#ascend-flight-controller-rev2)). The update
replaces whatever image the board is running, including a test build. If the
bootloader does not respond, unplug and reconnect the flight controller's USB
and try again. If the receiver's USB is also connected and the flight
controller does not appear, unplug and reconnect both.

Receiver flashing may erase the stored bind code. Rebind the receiver after an
update and complete a propeller-off control, direction, throttle-safety, and
failsafe check before flight.

Before updating, power off the aircraft, remove the propeller, and export
important models. Do not disconnect USB during a write. After both stages,
power-cycle the transmitter and bench-check its model selection, roles, stick
directions, endpoints, failsafe behavior, and buddy-box handoff before flight.

If the transmitter uses the M0 internal-flash model-storage fallback, firmware
flashing may reset its stored models. Export important models first. External
FRAM models normally survive, but they must still be inspected after updating.

### Release history

The first updater-enabled, end-to-end validated release is
`transmitter-gui-v2026.08.30.2`. Its signed/notarized macOS, Windows x64, and
Raspberry Pi ARM64 packages and both firmware images were built by GitHub
Actions. Live latest-release discovery, TLS download, and checksum validation
passed for both images. A physical Transmitter V3 was then updated through the
GUI, power-cycled, and reported working normally in the post-update bench test.

Release `transmitter-gui-v2026.09.01.1` is the minimum receiver safety baseline.
It includes the receiver UF2 and prevents an unbound receiver from
accepting every otherwise-valid control packet. The correction was verified on
physical hardware: the unbound receiver rejected packets and stayed in
failsafe, then stored bind code `9905` during an explicit bind and accepted
matching packets afterward. Flight-control surface movement was confirmed.

The bind-plug pin was subsequently moved to **D20/SDA** in commit `6d8f184`,
included in `transmitter-gui-v2026.09.14`. Follow the D20/SDA instructions in this
manual for this release; do not use older rudder-port bind-plug instructions.

Release `transmitter-gui-v2026.09.01.4` adds automatic support for newer
receiver hardware with the `RCRXBOOT` UF2 bootloader while preserving the
original Receiver V4 BOSSA path. It also makes the Firmware Update tab
scrollable. The newer receiver was flashed through the GUI, rebound, and passed
the flight-control bench test before publication.

Release `transmitter-gui-v2026.09.01.5` restores both rudder buttons to
press-release rudder trim. They no longer emit the temporary experimental
autolevel commands. The production receiver retains the current packet's
reserved auxiliary byte for Tx/Rx layout compatibility but deliberately ignores
it and contains no autolevel control path. Because this corrects the over-air
packet match, update the transmitter M0 and receiver from the same release,
rebind, and complete the full propeller-off control and failsafe test before
flight. Physical testing confirmed the rudder trims and matched production
Tx/Rx controls operate correctly after the `.5` update.

Release `transmitter-gui-v2026.09.14` adds aircraft selection and independent
V-tail rudder-input reversal to the configurator and transmitter firmware.
The pilot confirmed V-tail operation on the bench and in flight. Elevon
coverage is currently automated testing only. This release does not change
the production over-air control packet format.

Release `transmitter-gui-v2026.09.22` adds the D10/D7 button channels,
per-model trainer assignment and receiver CH5/CH6 outputs, and gives the
receiver 1 µs surface resolution (previously at least 3 µs steps).
`transmitter-gui-v2026.09.22.1` makes every configurator tab scrollable on
smaller displays.

Release `transmitter-gui-v2026.10.19` adds CH5 mode-linked surface rates and
the Speaker Test tab, with transmitter M0 firmware that supports both. It was
published without a macOS app (Apple notarization was blocked at the time);
use 2026.11.01 or later on a Mac.

Release `transmitter-gui-v2026.11.01` makes receiver firmware v7 one image for
the Rx V4 and the ASCEND flight controller's built-in receiver (servo outputs
plus SBUS), and adds flight controller updates to the configurator. Receiver
v7 was verified on the ASCEND board; its Rx V4 servo outputs have not been
tested yet, so bench-check a Rx V4 before flight.

Release `transmitter-gui-v2026.11.09` updates the ASCEND FC Rev.2 ArduPlane
image so the sensor orientation is built in. The configurator, transmitter and
receiver firmware are unchanged from 2026.11.01.

Release `transmitter-gui-v2026.11.14` adds Bind trim-save (hold the transmitter
Bind button for 1 second to save trims to the ASCEND flight controller) and
ships the ASCEND FC Rev.2 image with the flight-tested airplane setup, the
onboard GPS and a GPS readiness LED. Update the transmitter, receiver and
flight controller together, then rebind.

Release `transmitter-gui-v2026.11.15` adds flashing a firmware file from this
computer on the Firmware Update tab. Firmware is unchanged from 2026.11.14.

Release `transmitter-gui-v2026.11.19` fixes transmitter M0 updates on new
boards that have only the UF2 bootloader. With no application to run, such a
board stays in the bootloader with `RCTXBOOT` already mounted, and the updater
waited for a new drive that never appeared; uploading any sketch (for example
Blink) first was the workaround. The updater now reuses a mounted transmitter
bootloader drive, as the receiver path already did, and accepts the drive
remounting at the same path after a manual RESET double-tap. Firmware is
unchanged from 2026.11.14.

Release `transmitter-gui-v2026.11.19.1` adds one ASCEND FC default,
`RC6_OPTION 16`: CH6 (the transmitter's D7 button set to Channel 6 toggle)
selects AUTO, and CH6 low returns to the CH5 mode. Boards that never saved
`RC6_OPTION` pick it up after the flight controller update; a board where a
team already set it keeps its own value. Transmitter, receiver and
configurator are unchanged from 2026.11.19.

Release `transmitter-gui-v2026.12.6.1` ships receiver firmware v8: an unbound
receiver sends the SBUS board-test pattern (it can't arm the flight
controller; see [the receiver section](#one-receiver-firmware-for-rx-v4-and-the-ascend-flight-controller)),
and `SBUSTEST` sends it on demand. Use it with
[the board test](#board-test-for-newly-built-boards). Rebind after updating.
Transmitter and flight controller firmware are unchanged from 2026.12.4.1.

Release `transmitter-gui-v2026.12.7.1` changes only the transmitter's fault
signals: throttle safety lock now also sounds a two-note warning every 2 s,
and a LoRa radio that fails to start shows two short flashes and a pause
instead of the same fast blink (see
[Normal Transmitter Operation](#normal-transmitter-operation)). Receiver and
flight controller firmware are unchanged from 2026.12.6.1.

Release `transmitter-gui-v2026.12.8.1` adds what the
[ASCEND Board Test app](#ascend-board-test-app) needs: the transmitter's
Config Mode `IO` and `SELFTEST` commands, and receiver firmware v9, whose
`STATUS` reports the servo outputs. Rebind receivers after updating. Flight
controller firmware is unchanged from 2026.12.7.1.

### Assigning Instructor or Student Role

Flashing the ESP32-C3 erases its stored role. The configurator reads the role
before flashing and sets it again afterward: Student stays Student, anything
else (including a new or unconfigured board) becomes Master. If the M0 is not
in Config, Simulator or Setup mode the ESP32 refuses the change, and the
configurator asks for the transmitter to be restarted before retrying.

With current V3 firmware, only the ESP32-C3 USB cable is needed:

1. Keep the aircraft powered off.
2. Start the transmitter in Config, Simulator, or Setup mode.
3. Open the **Instructor / Student** tab.
4. Select the ESP32-C3 USB port and click **Connect**.
5. Confirm the displayed MAC address, M0 mode, and existing role.
6. Select **Set as Instructor (Master)** or **Set as Student**.
7. Confirm the warning and wait for readback verification.
8. Restart the transmitter before normal operation.

The firmware refuses role changes in Flight or Bind mode. When either processor
has older firmware that does not report M0 mode, connect the M0 USB port through
the Models header as a Config Mode safety proof, or update both processors.

Never leave both radios assigned as Master or both assigned as Student.

The config protocol uses text commands such as `PING`, `INFO`, `READ`, `WRITE`, and `RANGE`.

## ASCEND Flight Control

ASCEND Flight Control is the ground station for the ASCEND flight controller
(ArduPlane). It plans missions on a built-in map, edits flight controller
settings, connects over MAVLink (USB, telemetry radio or SITL), and uploads
missions with read-back verification:

```text
ascend_flight_control/ascend_flight_control.py
```

Run:

```bash
cd "ascend_flight_control"
python3 ascend_flight_control.py
```

See `ascend_flight_control/README.md` for how editor actions map to ArduPlane
mission items.

The RC Configurator is also built into ASCEND Flight Control as its
**RC Configurator** tab. `fram_gui_models.py` still runs on its own and is what
the release workflow packages.

## Known Good Fallback Points

Important commits/tags:

| Commit / Tag | Meaning |
| --- | --- |
| `rc-lag-flight-proven-2026-06-17` | Flight-proven low-lag RC control behavior |
| `rc-trims-flight-proven-2026-06-17` | Flight-proven physical trims |
| `675cd95` | Adds throttle timer buzzer warning |
| `transmitter-gui-v2026.09.01.5` | Validated matched production Tx/Rx packet layout and rudder trim |
| `transmitter-gui-v2026.09.14` | Aircraft-type GUI and firmware; V-tail bench/flight-tested, elevons awaiting hardware testing |
| `transmitter-gui-v2026.10.19` | Mode-linked rates and Speaker Test; flown on BOREALIS V2 on 2026-10-20 (pilot report) |
| `transmitter-gui-v2026.11.09` | Bench-tested ASCEND FC Rev.2 image with built-in sensor orientation; receiver v7 Rx V4 outputs untested |

## BOREALIS V2 ArduPlane Operation

These instructions apply to the custom BOREALISv2Servo flight controller with
the non-inverted SBUS receiver bridge, not the direct-servo receiver described
above. Calibrations, failsafes, servo directions and travel remain aircraft-specific.

### Arming With Flight Trims

The training preset now includes `RC_OPTIONS 96`:

- Bit 5 / value 32 retains the requirement for throttle at idle when arming.
- Bit 6 / value 64 skips the neutral-roll/pitch/yaw check when arming, so a
  transmitter trim adjustment does not itself prevent arming. Deliberately
  deflected surface-control sticks are also allowed by this setting.

In QGroundControl, open Parameters, search for **RC_OPTIONS**, and edit it
while disarmed with the propeller removed. Keep **Arming check throttle for 0
input** checked and check **Skip the arming check for neutral Roll/Pitch/Yaw
sticks**. For this profile, these are the only selected bits; confirm the value
is **96** and click **Save**. Reconnect/read back the parameter to verify it.
Review any existing extra bits before replacing settings on a different aircraft.

This setting does not save trims, recalibrate the radio, or change FBWA's
interpretation of stick commands. Other configured arming checks still apply.
The PCB button requires fresh healthy RC, idle throttle, on-ground eligibility
and MANUAL or FBWA throughout a two-second hold. Release the button after each
attempt; it must also be released after startup. Hold again at idle on the
ground to disarm. L3 is solid when armed and normally slow-blinks when disarmed
and ready; failsafe patterns can take priority. Working control surfaces or lit
IMU/barometer health LEDs alone do not prove arming will pass.

Successful physical-button arming, user-reported motor response and button
disarming were verified on 2026-10-18 after restoring matched TX/FC centers.
That test used `RC_OPTIONS=32`; the value 96 has not been read back on the
BOREALIS V2 board. The ASCEND FC Rev.2, set up from the same profile, reads
back `RC_OPTIONS=96` and armed with its button in MANUAL on 2026-11-04.

### Radio Calibration And Lower MANUAL Rates

1. Remove the propeller and isolate motor power for calibration. Back up the
   transmitter model and FC parameters. Use the intended neutral baseline;
   zeroing an already-calibrated radio's subtrims alone changes its relationship
   to the FC's saved centers.
2. Set aileron, elevator and rudder to 100% rates, or check **High Rates
   Active**, which overrides them (throttle is always at its full range).
   Calibrate full stick travel, then finish with surface sticks centered and
   throttle down.
3. Save the full-range FC calibration. Lower surface rates, such as 50%, may
   then be used in MANUAL without recalibrating. Preserve the centers,
   reversals and endpoint settings used for calibration.
4. Check direction, neutral, useful surface travel and mode changes with the
   propeller removed. Lower rates send smaller pilot commands within the saved
   range; reaching the full calibrated endpoints is not required for arming.

In FBWA, full calibrated roll/pitch input permits the full configured bank and
pitch command range. Reduced transmitter rates reduce that requested range,
not the FC's corrective servo authority. Expo can soften center-stick response
without reducing full-stick input. Set servo-output limits for the aircraft's
required safe travel rather than using them as a MANUAL-only rate adjustment.

Rates are selected in the saved model. Since release 2026.10.19, the same
AUX/CH5 button can select both the flight mode and the surface rates:

1. Use transmitter M0 firmware and a configurator from 2026.10.19 or later
   (2026.11.01 or later on a Mac). Back up the model first and keep the
   aircraft powered off while editing.
2. Keep D10 assigned to **Channel 5 — Toggle** for the current MANUAL/FBWA setup.
3. Under **Button channels → Mode-linked rates**, select **FBWA at CH5 low** or
   **FBWA at CH5 high**, matching the actual FC mode mapping. On BOREALIS V2
   the FC read back `FLTMODE_CH=5`, `FLTMODE1=5` (FBWA, CH5 low) and
   `FLTMODE6=0` (MANUAL, CH5 high) on 2026-10-19. Check it again on any other
   FC.
4. Save the model and restart normally with throttle down. The FBWA position
   now uses full rudder/aileron/elevator rates; the MANUAL position restores
   the selected rates. If High Rates Active is already on, MANUAL remains at
   full rates too. Throttle, expo, trims, endpoints and reversals are preserved.
5. With the propeller removed, verify FC mode and surface input range in both
   positions, including idle throttle and centered-stick values. CH5 starts
   low on power-up. Switching with an off-center stick changes its command.

This option is off for existing models until enabled. It follows the radio's
CH5 state and receives no actual FC mode feedback; failsafes or another mode
source can change the FC mode independently. It does not change trim profiles.
The stored **DR Switch** field remains unused. The broken CH6 button on the old
prototype is not needed. Older GUIs erase the new setting when saving models.
See [button-channel notes](BUTTON_CHANNELS.md#ch5-mode-linked-surface-rates--released-in-20261019).

The Research model on the old TX uses CH5 low = FBWA with full rates and
CH5 high = MANUAL with aileron 30%, elevator 80%, rudder 50%. The setting was
found cleared on 2026-10-19 and restored, with a byte-for-byte readback of
the model memory (the cause was not established; an older configurator saving
the model would clear it). Edit this model only with a configurator from
2026.10.19 or later, and read back the active model's rate selector after any
edit, import or firmware update.

If FBWA turns are too wide, check transmitter rates before raising FC angle
limits. With matched calibration, a 30% roll input requests about 13.5 degrees
when the bank limit is 45 degrees. This is an illustration; actual requested
angles depend on calibration, trim, High Rates Active and other limiters.
Check RC input and NAV_CONTROLLER_OUTPUT requested bank/pitch with the
propeller removed. Ground tests can encounter speed-based bank limiting and
do not establish airborne limits. If the FC requests adequate bank but the
airplane fails to reach it in flight, investigate tracking rather than simply
increasing the limit. Full input in FBWA and reduced input in MANUAL can use
the optional mode-linked rates described above; verify them on hardware first.

Three successful flights were reported on 2026-10-18: smooth FBWA autolevel,
working MANUAL control and successful repeated mode switching, with limited
FBWA maneuverability at aileron 30% and elevator 80%. After a new receiver antenna
and insulating the receiver from the FC, five flights on 2026-10-20 went well
overall, including FBWA recovery from unusual attitudes. FBWA bank and pitch
authority still felt limited, and the airplane turned left better than right
in both modes; the cause has not been found. These are pilot reports;
the rate selector was not read back that day.

### Aircraft Trim And FBWA

In MANUAL, transmitter flight trims offset surface commands. In FBWA, roll and
pitch input requests attitude: an unsaved roll-trim change can request a bank,
and pitch trim can request a different nose attitude. The FC cannot identify
trim-button input separately from stick movement. FBWA holds attitude, not
altitude. Rudder remains a manual input plus configured coordination/mixing.

Get the basic trim right with the linkages first. After that, trim with the
transmitter trims as usual and save them to the FC with the **Bind button**.
The FC's arming check and FBWA both treat a stick that is away from its saved
centre as a command. A trim that has not been saved therefore stops the FC
arming ("Roll (RC1) is not neutral") and makes FBWA bank or pitch by itself.

**Trim-save with the Bind button.** Hold Bind for **1 second** while flying
or on the ground. The transmitter sends one pulse on Channel 7 and plays two
short chirps. The FC (ArduPlane `RC7_OPTION 155`, set in the ASCEND board
defaults) then saves, at the same moment:

- the present surface positions as the new servo centres (`SERVOx_TRIM`), and
- the present stick positions, trims included, as the new stick centres
  (`RCx_TRIM` for roll, pitch and yaw; not throttle).

Nothing moves when you press it, and afterwards the centred sticks count as
neutral. **Leave the transmitter trims where they are after a save. Do not
zero them**: that would put the aircraft out of trim and fail the arming check
again.

When the save is accepted, the FC's **status LED blinks fast for 3 seconds**
(faster than the start-up blink) and a ground station shows "trim complete".
The chirps only mean the transmitter sent the request; in flight, check the
LED after landing. The FC rejects the save, without saving anything, when:

- it is not in **MANUAL**,
- a stick is more than 20% of its travel away from centre,
- the aircraft is rotating faster than 30°/s, or
- the radio link is in failsafe.

Ground trim before a first flight: power up in MANUAL (the FC moves the
surfaces while disarmed, throttle stays off), set the surfaces neutral with
the transmitter trims, release the sticks, keep the aircraft still, and hold
Bind for 1 second. Wait for the fast LED blink. In the air: trim in MANUAL
until it flies straight hands-off, then hold Bind for 1 second in level
flight with the sticks released. Each save replaces the previous one. A
surface that needs more than 20% of stick travel as trim is a linkage
problem; fix it mechanically.

The transmitter ignores Bind for trim-save on a student radio, while a
student has control in trainer mode, in Simulator mode and during the
power-up throttle lock. Bind held at power-up still enters bind mode. D10
(Channel 5) and D7 (Channel 6) are not used by trim-save. Receivers need the
2026-11-14 or later firmware to pass Channel 7; with older receiver firmware
the button does nothing.

`SERVO_AUTO_TRIM` is another built-in option for suitable installations, but
requires adequate ground-speed and airspeed estimates. Do not assume it will
operate in this GPS-free training configuration. `RC_OPTIONS=96` only addresses
arming; it does not substitute for either trim method.

References: [radio calibration](https://ardupilot.org/plane/docs/common-radio-control-calibration.html),
[RC options](https://ardupilot.org/plane/docs/common-rc-options.html),
[FBWA](https://ardupilot.org/plane/docs/fbwa-mode.html),
[trim-save auxiliary function](https://ardupilot.org/plane/docs/common-auxiliary-functions.html),
and [automatic servo trim](https://ardupilot.org/plane/docs/auto-trim.html).

## ASCEND Flight Controller Rev.2

The ASCEND FC Rev.2 combines an STM32H743 ArduPlane flight controller with a
built-in SAMD21 + RFM95W receiver. The receiver runs the standard receiver
firmware and sends SBUS to the FC. Firmware images:
[flight controller firmware](flight_controller_firmware/README.md).

**Firmware.** Board `ASCENDFCRev2`, board ID 65093. Outputs 1–4 are throttle,
aileron, elevator and rudder: the reverse of the BOREALIS V2 order, so never
flash V2 firmware on this board (the configurator's board-ID check prevents
it). Update with **Firmware Update → Flight controller (ArduPlane)**.

**Sensor orientation.** From release 2026.11.09 the IMU and compass rotations
are built into the firmware, and the standard mounting (components up, I2C
header forward) is `AHRS_ORIENTATION=0`. A board set up with 2026.11.01 used
`AHRS_ORIENTATION=14`; updating keeps that parameter, so set it to 0, then
redo the accelerometer and compass calibrations and the level calibration in
the airplane before flight.

**Receiver.** Update the built-in receiver through its own USB connector with
**Receiver**, then rebind; the update clears the bind code. ArduPlane reads
the SBUS on `SERIAL2` (`SERIAL2_PROTOCOL=23`, the default).

**Flight setup built in.** From release 2026.11.14 a new board comes up with
the setup flown on 2026-11-14 (ASCEND FC V4, FBWA and AUTOTUNE, no airspeed
sensor):

| Setting | Value |
| --- | --- |
| Mode switch | `FLTMODE_CH 5`: low `FLTMODE1 5` (FBWA), high `FLTMODE6 0` (MANUAL) |
| AUTO switch | `RC6_OPTION 16`: CH6 high = AUTO; CH6 low returns to the CH5 mode (from 2026.11.19.1) |
| Limits | `ROLL_LIMIT_DEG 55`, `PTCH_LIM_MAX_DEG 30` |
| Response | `RLL2SRV_TCONST 0.3`, `PTCH2SRV_TCONST 0.45`, `RLL2SRV_RMAX 90`, `PTCH2SRV_RMAX_UP 90`, `PTCH2SRV_RMAX_DN 90`, `AUTOTUNE_LEVEL 7` |
| Roll rate gains | `RLL_RATE_P 0.0590127`, `RLL_RATE_I 0.0590127`, `RLL_RATE_D 0.0032653`, `RLL_RATE_FF 0.0900232`, `RLL_RATE_FLTT 5.30516`, `RLL_RATE_FLTD 10` |
| Pitch rate gains | `PTCH_RATE_P 0.125405`, `PTCH_RATE_I 0.667278`, `PTCH_RATE_D 0.0034061`, `PTCH_RATE_FF 0.667278`, `PTCH_RATE_FLTT 3.53678`, `PTCH_RATE_FLTD 10` |
| Trim-save | `RC7_OPTION 155` (Bind button, see [Aircraft Trim And FBWA](#aircraft-trim-and-fbwa)) |
| GPS / AHRS | `GPS1_TYPE 1` (onboard u-blox over I2C), `AHRS_EKF_TYPE 3`, full arming checks |
| No airspeed sensor, no SD card | `ARSPD_TYPE 0`, `LOG_BACKEND_TYPE 0` |

The mode switch pairs with the transmitter model's full surface rates at CH5
low (`ch5_rate_mode 1`). On the transmitter, set **D10 / Trainer** to **Channel 5 —
Toggle** and **D7 / Aux** to **Channel 6 — Toggle**: D10 then toggles FBWA and
MANUAL, and D7 toggles AUTO. Both start low at power-up (FBWA, not AUTO).
Leave AUTO with D7, which returns to the CH5 mode. Pressing D10 in AUTO also
leaves AUTO, but toggles CH5 to the other mode; CH6 stays high, so the next D7
press does nothing and a second press enters AUTO. ArduPlane does not check for
a GPS fix or a mission when the mode changes, so AUTO can be selected on the
bench without a fix. The arming checks are the guard: the airplane won't arm
without a 3D GPS fix. With no mission loaded, AUTO ends at once and switches
to RTL. On the instructor's radio, D10 cannot be both the
CH5 mode button and the trainer hand-off; choose one per model. The gains were tuned on one airframe; a different
airplane should run AUTOTUNE starting from them.

**What a builder still does:** accelerometer calibration, compass
calibration, Level Horizon with the airplane level in its flying attitude,
radio calibration and bind, then trims with the Bind trim-save button.

**Updating an existing board:** firmware defaults only apply to settings that
were never saved, so a board that is already set up keeps its own values.
Set the values in the table by hand if you want this setup on such a board,
and check `RC7_OPTION`.

**GPS LED:** off = no 3D fix; blinking = fix, but the AHRS is not yet ready
to arm; solid = GPS will not block arming. Arming requires a GPS lock.

**Limits of the board.** There is no SD card, so there are no onboard flight
logs; record a MAVLink telemetry log from a ground station if you need one.
There is no airspeed sensor input on the standard build.

**Arming.** The PCB ARM button works only in MANUAL or FBWA, with healthy RC,
idle throttle and a two-second hold. If a switch position is set to another
mode (for example AUTOTUNE), arm in MANUAL and then switch.

The first flight was reported on 2026-11-03. The built-in setup above was
flown on a V4 board on 2026-11-14 in FBWA and AUTOTUNE (pilot report: smooth
FBWA levelling, good response).

### Board Test For Newly Built Boards

`fc_board_test.py` checks a newly assembled ASCEND FC on the bench, with no
transmitter, and lists what to fix:

| Part | Checked |
| --- | --- |
| IMU (LSM6DSO32, SPI2) | chip ID, healthy, about 1 g, not rotating |
| Baro (MS5611, SPI1) | calibration PROM and CRC, plausible pressure and temperature |
| Compass (MMC5983MA, I2C 0x30) | answers on I2C, plausible field strength |
| GPS (u-blox, I2C 0x42) | answers on I2C and is detected (a fix is not needed indoors) |
| I2C1 bus | which addresses answer |
| Receiver radio (RFM95W) | answered at startup (reported over SBUS CH8) |
| Receiver → STM32 SBUS | the STM32 reads the receiver's test pattern |

It runs the STM32 on a separate **factory test image**
(`flight_controller_firmware/ASCENDFCRev2/factory-test.apj`, board
`ASCENDFCRev2Test`). The flight image stops starting up at the first missing
sensor and hides the rest; the test image keeps going and also reports why a
part is missing (raw chip ID, PROM words, I2C scan). It is not for flight and
the configurator never installs it.

1. Flash the board with the configurator as usual: bootloader, ArduPlane
   and **Receiver** firmware (2026.12.6.1 or later). Leave the receiver
   unbound, so it sends the test pattern.
2. Connect **only the flight controller's USB**. On this board revision the
   STM32 and receiver USB connectors share VBUS with no diode, so with both
   cables in, usually only one of them shows up on the computer. Close ASCEND
   Flight Control and QGroundControl, which hold the port.
3. From the repository folder, with Python and `pymavlink` and `pyserial`
   installed, run:

   ```
   python fc_board_test.py --flash-test
   ```

4. Fix what it lists and run `python fc_board_test.py` again (the test image
   stays on between reworks). Keep the board still while it collects data.
5. When everything passes, run `python fc_board_test.py --flash-release` (or
   use the configurator's **Download and Flash Latest**), then bind the
   receiver. Parameters and calibrations are kept across both images.

Each board is named by the first six digits of its STM32 unique ID, printed
at the top of the report: write it on the board. Every run is logged to
`board_test_results.csv`, and `python fc_board_test.py --history` lists the
latest result for every board, marking those that passed as READY.

## ASCEND Board Test App

`ascend_board_test.py` is one bench app for every ASCEND board. It tests the
transmitter, receiver and flight controller now; the other boards are listed
but not built yet. Plug a board in and it recognizes it by its USB ID, runs
every automatic check, then asks for the steps that need a person (move the
sticks, press each button, confirm the speaker and display, switch on
normally next to a receiver to prove the radio transmits, restart in simulator
mode for Bluetooth, get a GPS fix, drive the FC's channels from a
bound transmitter). It ends with a pass/fail list and what to fix, and saves
every run. See `board_test/README.md` for each check.

It needs transmitter firmware with the `IO` and `SELFTEST` Config Mode
commands and receiver firmware v9 (`STATUS ... out=`). The flight controller
test reuses `fc_board_test.py`'s checks and offers to install the factory
test image. Bluetooth scanning uses `bleak`; on a Mac, allow Bluetooth for the
app (or the terminal) the first time.

Each RC Configurator release also has the app ready to run:
`ASCEND-Board-Test-macOS-ARM64.zip`, `ASCEND-Board-Test-Windows-x64.zip` and
`ASCEND-Board-Test-Raspberry-Pi-ARM64.zip`. `--self-test` checks a packaged
build without opening a window.

Two transmitter faults it now names directly:

- **No status LED, and the Tx only shows up after a double-tap of reset**
  (the RCTXBOOT drive): the app finds the bootloader and points at the
  32.768 kHz crystal. The firmware waits for that crystal before USB starts,
  while the bootloader does not need it. Reflow the crystal and its two load
  capacitors.
- **The M0 is on USB but silent in Config Mode:** it is waiting for the
  ESP32. If the ESP32's own USB port does not appear (or only with BOOT held),
  its firmware is not running: flash it, then check its 3.3 V and GND joints.

## Troubleshooting

### BOREALIS V2 Control Surfaces Work But Motor Will Not Arm

Read QGroundControl's latest arming message and check the actual flight mode.
On 2026-10-18, `Arm: Roll (RC1) is not neutral` identified a radio-center mismatch;
after a link interruption, `PreArm: RTL mode not armable` identified the need
to reselect MANUAL/FBWA. Apply the documented RC_OPTIONS policy and verify
healthy RC and idle throttle rather than changing firmware or guessing from
sensor LEDs. See [BOREALIS V2 ArduPlane Operation](#borealis-v2-arduplane-operation).

### ASCEND FC Rev.2 ARM Button Does Nothing

The button is ignored outside MANUAL and FBWA. Switch to MANUAL, keep the
throttle at idle, and hold the button for two seconds. If it still does not
arm, read the pre-arm message in the ground station.

### Transmitter Does Not Send

- Check throttle was low at boot.
- Make sure not in setup mode or config mode.
- Check LoRa wiring: CS D8, IRQ D3, RST D4.
- Reflash transmitter firmware.

### Receiver Does Not Move Servos

- Confirm the receiver has been explicitly bound to the active transmitter
  model. A receiver with no stored bind code intentionally rejects all control
  packets.
- If the receiver was just flashed, repeat the complete bind sequence; flashing
  may clear its stored bind code.
- If the bind code was changed in the GUI, save it to the transmitter, restart
  the transmitter, and rebind the receiver.
- Confirm transmitter is sending normal packets.
- Check receiver LED state.
- Keep all channel endpoints within 1000–2000 µs. An out-of-range command on
  any channel causes the receiver to reject the entire packet.
- Check servo output pins and power.

### Only One Mixed Surface Moves

- V-tail needs the RUD and ELE receiver sockets; elevons need AIL and ELE.
- Confirm the aircraft type is saved in the active model and the M0 has current firmware.
- Check both output endpoint ranges and the relevant axis rates/trims.
- Move pitch and yaw/roll separately; simultaneous commands can cancel on one
  output or reach its limit.
- With power off, swap servos between sockets to determine whether the symptom
  follows a servo or an output. Return to the known wiring afterward; this is
  a diagnostic step, not a general direction correction.

### V-tail Pitch Is Correct But Yaw Is Backward

Toggle **Reverse rudder input (V-tail only)**, save, and restart in flight mode.
Keep the wiring and output reversal settings that give correct pitch. Recheck
trim. If only the aileron-to-rudder contribution is backward, change the sign
of **Rudder amount** instead.

### Desktop GUI Cannot Connect

- Confirm transmitter is in USB config mode, not normal Flight Mode. Hold Bind
  and Aileron Trim Right while powering the transmitter, then release them
  after startup.
- Refresh serial ports.
- Select the **Altitude RC TX M0** `/dev/cu.usbmodem...` port on macOS, not the
  separate ESP32-C3 port.
- Replug a known data-capable USB cable if the port is missing. Double-tap
  RESET enters the bootloader for recovery; it does not enter Config Mode.
- Close other serial monitors or configurator instances using the same port.

Seeing a serial device in the list does not prove Config Mode is active. The
GUI connects only after the M0 configurator service answers its `PING` command.

### Firmware Update Cannot Check GitHub

- Confirm the computer has internet access and GitHub is reachable.
- Use configurator release `transmitter-gui-v2026.08.30.2` or later; older
  releases do not contain the firmware manifest and verified images.
- Do not bypass a checksum failure. Retry the download and report the release
  tag and error if it fails again.

### SAMD21 UF2 Drive Does Not Appear

- Confirm the larger M0 USB connector is attached.
- Double-tap the SAMD RESET button when the updater prompts.
- Try a known data-capable USB cable and connect directly to the computer.

### ESP32-C3 Flashing Cannot Connect

- Confirm the small ESP USB connector and its serial port are selected.
- Hold BOOT, tap RESET, release BOOT, and retry.
- Do not select the **Altitude RC TX M0** port for the ESP32-C3 stage.

### Buzzer Too Quiet

Current hardware uses a low-side 2N7002 driver on D11. The software cannot significantly increase volume beyond pattern/frequency changes. Future hardware revisions should consider a louder active buzzer, a better piezo transducer, or a stronger driver.

## Maintenance Notes

Update this manual whenever:

- Pin mappings change.
- Boot modes change.
- New setup menu items are added.
- Firmware warning behavior changes.
- GUI fields or serial protocol change.
- A new flight-proven fallback tag is created.
