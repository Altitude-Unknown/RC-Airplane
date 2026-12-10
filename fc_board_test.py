#!/usr/bin/env python3
"""ASCEND flight controller board test: "does everything on this board work?"

Checks a freshly built ASCEND FC (Rev.2 / V4) on the bench, with no
transmitter, and says which part to go and fix:

  IMU    LSM6DSO32 on SPI2      chip ID, healthy, ~1 g and still
  Baro   MS5611 on SPI1         PROM/CRC, healthy, plausible pressure
  Mag    MMC5983MA on I2C1      answers at 0x30, healthy, plausible field
  GPS    u-blox on I2C1         answers at 0x42, detected (a fix is a bonus)
  Rx     onboard SAMD21/RFM95   LoRa radio answers; SBUS reaches the STM32

Only the flight controller's (STM32) USB cable is needed. No transmitter:
an unbound receiver (rx firmware v8+, i.e. any new board or one whose
firmware was just flashed) sends a fixed SBUS test pattern on its own, and
the STM32 must read it back. CH8 of the pattern reports the LoRa radio.
For an already-bound receiver, also plug in its USB so the test can send the
SBUSTEST command (on Rev.2 boards both ports often do not enumerate at once).

The STM32 must run the factory test image (ASCENDFCRev2Test). The normal
flight image stops at the first missing sensor and hides the rest.

  python fc_board_test.py --flash-test       flash the test image, then test
  python fc_board_test.py                    test (test image already on)
  python fc_board_test.py --flash-release    flash the flight image afterwards
  python fc_board_test.py --history          latest result for every board

Each board is named by the first 6 digits of its STM32 UID (printed at the
top of the report; write it on the board). Every run is logged to
board_test_results.csv next to this script.

Parameters and calibrations are kept when switching images.
"""
from __future__ import annotations

import argparse
import math
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
TEST_IMAGE = HERE / "flight_controller_firmware" / "ASCENDFCRev2" / "factory-test.apj"
RELEASE_IMAGE = HERE / "flight_controller_firmware" / "ASCENDFCRev2" / "arduplane.apj"

ARDUPILOT_USB_IDS = {(0x1209, 0x5740), (0x1209, 0x5741)}
RECEIVER_USB_IDS = {(0x1209, 0xA5C1), (0x239A, 0x800B)}

# Must match SBUS_TEST_US in rx_firmware/rx_firmware.ino (rx firmware v8+).
# CH3 900 us keeps ArduPlane in throttle failsafe; CH8 reports the LoRa radio.
SBUS_TEST_US = [1300, 1700, 900, 1600, 1050, 1100, 1150]
SBUS_RADIO_OK_US, SBUS_RADIO_FAIL_US = 1800, 1200
SBUS_TOLERANCE_US = 3

LSM6DSO32_WHO_AM_I = 0x6C
MMC5983_ADDR = 0x30
UBLOX_ADDR = 0x42

COLLECT_SECONDS = 12


# --------------------------------------------------------------------------
# Results
# --------------------------------------------------------------------------

PASS, FAIL, WARN, SKIP = "PASS", "FAIL", "WARN", "SKIP"


@dataclass
class Result:
    name: str
    status: str = SKIP
    detail: str = ""
    fixes: list[str] = field(default_factory=list)


# --------------------------------------------------------------------------
# Ports
# --------------------------------------------------------------------------

def _ports():
    from serial.tools import list_ports
    return list(list_ports.comports())


def _text(p):
    return " ".join(filter(None, (p.product, p.description, p.manufacturer))).lower()


def find_fc_ports():
    return [p for p in _ports() if (p.vid, p.pid) in ARDUPILOT_USB_IDS]


def find_rx_ports():
    return [p for p in _ports()
            if (p.vid, p.pid) not in ARDUPILOT_USB_IDS
            and ((p.vid, p.pid) in RECEIVER_USB_IDS or "altitude rc rx" in _text(p))]


def one_fc_port():
    ports = find_fc_ports()
    if not ports:
        hint = (" The receiver is connected: unplug BOTH cables, plug in the flight controller first, "
                "wait 5 s, then the receiver." if find_rx_ports() else "")
        sys.exit("No flight controller found. Plug in the STM32 USB port "
                 "(if the board is blank, flash it with the Configurator first)." + hint)
    if len(ports) > 1:
        sys.exit("More than one flight controller is connected. Test one board at a time.")
    return ports[0].device


# --------------------------------------------------------------------------
# Flashing
# --------------------------------------------------------------------------

def _flash_in_process(image: Path, port: str):
    import ardupilot_uploader
    import firmware_updater
    board_id = ardupilot_uploader.firmware(str(image)).property("board_id")
    try:
        firmware_updater.flash_flight_controller({board_id: image}, port)
    except firmware_updater.FirmwareUpdateError as exc:
        sys.exit(f"Flashing failed: {exc}")


def flash(image: Path):
    if not image.exists():
        sys.exit(f"Missing firmware image: {image}")
    port = one_fc_port()
    print(f"Flashing {image.name} to {port} ...", flush=True)
    if getattr(sys, "frozen", False):
        # A packaged app (the ASCEND Board Test release) has no Python to run
        # the uploader script with, so flash in-process like the Configurator.
        _flash_in_process(image, port)
    else:
        proc = subprocess.run([sys.executable, str(HERE / "ardupilot_uploader.py"), "--port", port, str(image)],
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        if proc.returncode != 0:
            print(proc.stdout[-2000:])
            sys.exit("Flashing failed. Close any ground station app that holds the port and try again.")
    print("Flashed. Waiting for the board to restart ...", flush=True)
    deadline = time.monotonic() + 30
    time.sleep(3)
    while time.monotonic() < deadline:
        if find_fc_ports():
            time.sleep(2)
            return
        time.sleep(0.5)
    sys.exit("The board did not come back on USB after flashing. Unplug and replug it, then run the test again.")


# --------------------------------------------------------------------------
# Receiver
# --------------------------------------------------------------------------

def rx_command(ser, command, timeout):
    ser.reset_input_buffer()
    ser.write((command + "\n").encode())
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        line = ser.readline().decode(errors="replace").strip()
        if line.startswith(("STATUS", "OK", "ERR")):
            return line
    return None


def rx_status_fields(line):
    return dict(re.findall(r"(\w+)=(\S+)", line or ""))


# --------------------------------------------------------------------------
# Flight controller telemetry
# --------------------------------------------------------------------------

class Telemetry:
    def __init__(self):
        self.texts: list[str] = []
        self.last: dict = {}
        self.rc_frames: list = []
        self.params: dict = {}

    def feed(self, msg):
        t = msg.get_type()
        if t == "STATUSTEXT":
            if msg.text not in self.texts:
                self.texts.append(msg.text)
        elif t == "PARAM_VALUE":
            self.params[msg.param_id] = msg.param_value
        elif t == "BAD_DATA":
            return
        else:
            self.last[t] = msg
            if t == "RC_CHANNELS":
                self.rc_frames.append(msg)

    def text(self, prefix):
        found = [x for x in self.texts if x.startswith(prefix)]
        return found[-1] if found else None


def connect(port):
    from pymavlink import mavutil
    m = mavutil.mavlink_connection(port, baud=115200)
    if not m.wait_heartbeat(timeout=15):
        sys.exit(f"No MAVLink heartbeat from {port}. Close QGroundControl / ASCEND Flight Control and retry.")
    M = mavutil.mavlink
    # Message intervals are not saved to parameters (REQUEST_DATA_STREAM is).
    for msg_id, hz in ((M.MAVLINK_MSG_ID_SYS_STATUS, 2), (M.MAVLINK_MSG_ID_RAW_IMU, 5),
                       (M.MAVLINK_MSG_ID_SCALED_PRESSURE, 5), (M.MAVLINK_MSG_ID_GPS_RAW_INT, 2),
                       (M.MAVLINK_MSG_ID_RC_CHANNELS, 20)):
        m.mav.command_long_send(m.target_system, m.target_component, M.MAV_CMD_SET_MESSAGE_INTERVAL,
                                0, msg_id, 1e6 / hz, 0, 0, 0, 0, 0)
    m.mav.command_long_send(m.target_system, m.target_component, M.MAV_CMD_REQUEST_MESSAGE,
                            0, M.MAVLINK_MSG_ID_AUTOPILOT_VERSION, 0, 0, 0, 0, 0, 0)
    for name in (b"GPS1_TYPE", b"SERIAL2_PROTOCOL", b"COMPASS_ENABLE"):
        m.mav.param_request_read_send(m.target_system, m.target_component, name, -1)
    return m


def pump(m, tel, seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        msg = m.recv_match(blocking=True, timeout=0.2)
        if msg is not None:
            tel.feed(msg)


def sensor_bits(tel, bit):
    s = tel.last.get("SYS_STATUS")
    if s is None:
        return False, False
    return bool(s.onboard_control_sensors_present & bit), bool(s.onboard_control_sensors_health & bit)


def i2c_acks(tel):
    line = tel.text("I2C1 ack:")
    if line is None:
        return None
    return {int(x, 16) for x in re.findall(r"\b([0-9A-F]{2})\b", line.split(":", 1)[1])}


# --------------------------------------------------------------------------
# Checks
# --------------------------------------------------------------------------

def check_imu(tel, M):
    r = Result("IMU (LSM6DSO32, SPI2)")
    _, gyro_ok = sensor_bits(tel, M.MAV_SYS_STATUS_SENSOR_3D_GYRO)
    _, accel_ok = sensor_bits(tel, M.MAV_SYS_STATUS_SENSOR_3D_ACCEL)
    diag = tel.text("V2 IMU:") or ""
    m = re.search(r"ID=([0-9a-fA-F]{2})/([0-9a-fA-F]{2})", diag)
    chip_id = int(m.group(2), 16) if m else None
    imu = tel.last.get("RAW_IMU")
    if imu and (imu.xacc or imu.yacc or imu.zacc):
        g = math.sqrt(imu.xacc ** 2 + imu.yacc ** 2 + imu.zacc ** 2) / 1000.0
        rot = max(abs(imu.xgyro), abs(imu.ygyro), abs(imu.zgyro)) / 1000.0
        if gyro_ok and accel_ok and 0.85 <= g <= 1.15 and rot < 0.15:
            r.status, r.detail = PASS, f"accel {g:.2f} g, gyro {rot:.3f} rad/s"
            return r
        r.status = FAIL
        r.detail = f"reads {g:.2f} g, gyro {rot:.3f} rad/s (healthy gyro={gyro_ok} accel={accel_ok})"
        if rot >= 0.15:
            r.status = WARN
            r.fixes.append("Keep the board still on the bench during the test, then run it again.")
        else:
            r.fixes.append("The IMU talks but its readings are off: check the LSM6DSO32 orientation and joints.")
        return r
    r.status = FAIL
    if chip_id is None:
        r.detail = "no IMU data and no probe result"
        r.fixes.append("Make sure the factory test image is on the board (--flash-test).")
    elif chip_id == 0x00:
        r.detail = f"chip ID 00 (expected {LSM6DSO32_WHO_AM_I:02X}): SDO/MISO not driven"
        r.fixes.append("Reflow the LSM6DSO32 (U3). ID 00 is how a bad joint showed on the first Rev.2 board.")
        r.fixes.append("Check FILTERED-3.3V at the IMU and that CS (PD5) reaches U3.")
    elif chip_id == 0xFF:
        r.detail = f"chip ID FF (expected {LSM6DSO32_WHO_AM_I:02X}): chip not answering"
        r.fixes.append("Check CS (PD5), FILTERED-3.3V and GND at the LSM6DSO32 (U3).")
    else:
        r.detail = f"chip ID {chip_id:02X} (expected {LSM6DSO32_WHO_AM_I:02X})"
        r.fixes.append("Wrong or corrupted ID: check SPI2 joints (PD3, PC2, PC3) or the part number.")
    return r


def check_baro(tel, M):
    r = Result("Baro (MS5611, SPI1)")
    present, healthy = sensor_bits(tel, M.MAV_SYS_STATUS_SENSOR_ABSOLUTE_PRESSURE)
    p = tel.last.get("SCALED_PRESSURE")
    prom_ok = "CRC ok" in (tel.text("MS5611 PROM4-7") or "")
    # If the IMU fails, startup stops before the baro's ground calibration and
    # ArduPilot reports it unhealthy even though it reads correctly. A good
    # PROM CRC plus a plausible live pressure is then enough.
    if present and (healthy or prom_ok) and p and 300 <= p.press_abs <= 1100:
        r.status, r.detail = PASS, f"{p.press_abs:.1f} hPa, {p.temperature / 100:.1f} C"
        if not (0 <= p.temperature / 100 <= 60):
            r.status = WARN
            r.fixes.append("Baro temperature looks wrong; recheck once the board is at room temperature.")
        return r
    r.status = FAIL
    prom0 = tel.text("MS5611 PROM0-3") or ""
    prom4 = tel.text("MS5611 PROM4-7") or ""
    words = re.findall(r"\b[0-9A-F]{4}\b", prom0 + " " + prom4)
    if p and present:
        r.detail = f"reads {p.press_abs:.1f} hPa (out of range)"
        r.fixes.append("The baro talks but reads nonsense: replace the MS5611.")
    elif not words:
        r.detail = "not detected, no PROM result"
        r.fixes.append("Make sure the factory test image is on the board (--flash-test).")
    elif all(w == "FFFF" for w in words):
        r.detail = "PROM reads all FFFF: the chip never drives SDO"
        r.fixes.append("Check CSB reaches the MS5611 (PA4), and PS is tied to GND (SPI mode).")
        r.fixes.append("Check FILTERED-3.3V and GND at the MS5611, then reflow or replace it.")
    elif all(w == "0000" for w in words):
        r.detail = "PROM reads all 0000: SDO/MISO held low"
        r.fixes.append("Reseat/reflow the MS5611 (this fixed the first Rev.2 board); check PA6 for a short to GND.")
    else:
        r.detail = f"PROM read but {('CRC bad' if 'CRC bad' in prom4 else 'driver rejected it')}"
        r.fixes.append("Marginal SPI1 joints (PA5/PA6/PA7) or a damaged MS5611: reflow, then replace.")
    return r


def check_mag(tel, M, acks):
    r = Result("Compass (MMC5983MA, I2C 0x30)")
    present, healthy = sensor_bits(tel, M.MAV_SYS_STATUS_SENSOR_3D_MAG)
    imu = tel.last.get("RAW_IMU")
    field_mg = math.sqrt(imu.xmag ** 2 + imu.ymag ** 2 + imu.zmag ** 2) if imu else 0.0
    if healthy and 100 <= field_mg <= 2000:
        r.status, r.detail = PASS, f"field {field_mg:.0f} mG (uncalibrated)"
        return r
    r.status = FAIL
    if acks is not None and MMC5983_ADDR not in acks:
        r.detail = "no answer at I2C address 0x30"
        if acks:
            r.fixes.append("The I2C bus works (other chips answer), so the MMC5983MA (U7) itself is off "
                           "the bus: reflow it and check its VDD/VDDIO.")
        else:
            r.fixes.append("Nothing answers on I2C1 at all; see the I2C bus line below.")
    elif tel.params.get("COMPASS_ENABLE") == 0:
        r.status = WARN
        r.detail = "COMPASS_ENABLE is 0 (a setting, not a hardware fault)"
        r.fixes.append("Set COMPASS_ENABLE to 1.")
    else:
        r.detail = f"answers on I2C but field {field_mg:.0f} mG (Earth's field is ~500 mG)"
        if field_mg < 100:
            r.fixes.append("Far too weak: check the SET/RESET capacitor on U7's CAP pin (pin 10) and its "
                           "joints, then VDD/VDDIO; replace U7 if those are good.")
        else:
            r.fixes.append("Far too strong: move magnets/steel tools away and rerun; if it stays, replace U7.")
    return r


def check_gps(tel, acks):
    r = Result("GPS (u-blox, I2C 0x42)")
    g = tel.last.get("GPS_RAW_INT")
    if g and g.fix_type >= 1:
        r.status = PASS
        r.detail = ("3D fix, " if g.fix_type >= 3 else "detected, no fix yet (normal indoors), ") + \
                   f"{g.satellites_visible} satellites"
        return r
    r.status = FAIL
    if tel.params.get("GPS1_TYPE") == 0:
        r.status = WARN
        r.detail = "GPS1_TYPE is 0 (GPS turned off by a setting)"
        r.fixes.append("Set GPS1_TYPE to 1 and reboot.")
    elif acks is not None and UBLOX_ADDR not in acks:
        r.detail = "no answer at I2C address 0x42"
        r.fixes.append("Check the GPS module's joints, its VCC and the RST/SAFEBOOT pins.")
    else:
        r.detail = "answers on I2C but ArduPilot did not detect a u-blox"
        r.fixes.append("Power-cycle the board and rerun; if it persists, check the GPS module.")
    return r


def check_i2c(acks):
    r = Result("I2C1 bus")
    if acks is None:
        r.detail = "no scan result (not the factory test image?)"
        return r
    names = {MMC5983_ADDR: "compass", UBLOX_ADDR: "GPS"}
    listed = ", ".join(f"0x{a:02X}" + (f" {names[a]}" if a in names else "") for a in sorted(acks)) or "none"
    if not acks:
        r.status, r.detail = FAIL, "no device answers"
        r.fixes.append("Bus fault: check SDA (PB9) / SCL (PB8) for shorts to GND/3.3 V and that the 2.2k pull-ups are fitted.")
    else:
        r.status, r.detail = PASS, f"answering: {listed}"
    return r


def match_test_pattern(frames):
    """Return (matching frame count, CH8 of the last match, last 8 channels seen)."""
    good, ch8, seen = 0, None, None
    for rc in frames:
        if rc.chancount < 8:
            continue
        vals = [getattr(rc, f"chan{i + 1}_raw") for i in range(8)]
        seen = vals
        # Once the IMU works and ArduPlane starts fully, the 900 us throttle
        # puts it in radio failsafe and it reports roll/pitch/yaw (CH1/2/4) at
        # their trim instead of the received value. Require the channels the
        # failsafe leaves alone: CH3 and CH5-CH7.
        if all(abs(vals[i] - SBUS_TEST_US[i]) <= SBUS_TOLERANCE_US for i in (2, 4, 5, 6)):
            good += 1
            ch8 = vals[7]
    return good, ch8, seen


def radio_from_ch8(radio, ch8):
    if ch8 is None:
        return
    if abs(ch8 - SBUS_RADIO_OK_US) <= SBUS_TOLERANCE_US:
        radio.status, radio.detail = PASS, "RFM95W answered at startup (reported over SBUS CH8)"
    elif abs(ch8 - SBUS_RADIO_FAIL_US) <= SBUS_TOLERANCE_US:
        radio.status, radio.detail = FAIL, "RFM95W did not answer at startup (reported over SBUS CH8)"
        radio.fixes.append("Check the RFM95W joints, its 3.3 V and NSS/RESET (D8/D4) to the SAMD21.")


def check_rx(m, tel, rx_port):
    radio = Result("Rx LoRa radio (RFM95W)")
    link = Result("Rx -> STM32 SBUS link")

    # 1) An unbound receiver (v8+) sends the test pattern by itself, so this
    #    works with only the flight controller's USB connected.
    good, ch8, seen = match_test_pattern(tel.rc_frames)
    if good >= 5:
        link.status, link.detail = PASS, f"STM32 read the receiver's test pattern ({good} updates)"
        radio_from_ch8(radio, ch8)
        return radio, link

    # 2) Otherwise ask for it over the receiver's USB (a bound receiver).
    if rx_port is None:
        link.status = FAIL
        radio.detail = "not tested (no test pattern and no receiver USB)"
        if seen:
            link.detail = f"STM32 reads RC but not the test pattern: {seen}"
            link.fixes.append("A transmitter may be on, or the receiver is bound. Turn the Tx off; "
                              "plug in the receiver USB so the test can send SBUSTEST.")
        else:
            link.detail = "STM32 saw no RC input from the receiver"
            proto = tel.params.get("SERIAL2_PROTOCOL")
            if proto is not None and int(proto) != 23:
                link.fixes.append(f"SERIAL2_PROTOCOL is {int(proto)}; set it to 23 (RCIN) and reboot.")
            link.fixes.append("Receiver firmware must be v8+ (flash it with the Configurator); an unbound v8 "
                              "receiver sends a test pattern on its own.")
            link.fixes.append("If it is v8 and unbound: open SBUS net, SAMD21 PB22 (pin 37) -> J3-30 -> "
                              "STM32 PC7 (pin 64). Probe for continuity and reflow.")
            link.fixes.append("Already bound? Plug in the receiver USB as well and rerun.")
        return radio, link

    import serial
    try:
        ser = serial.Serial(rx_port, 115200, timeout=0.1, write_timeout=1)
    except serial.SerialException as exc:
        radio.status, radio.detail = FAIL, f"cannot open {rx_port}: {exc}"
        return radio, link
    with ser:
        status = rx_command(ser, "STATUS", 2)
        if status is None:
            radio.status, radio.detail = FAIL, "receiver did not answer STATUS"
            radio.fixes.append("Flash the receiver firmware with the Configurator, then rerun.")
            return radio, link
        f = rx_status_fields(status)
        fw = f.get("firmware", "unknown")
        if f.get("radio") == "OK":
            radio.status, radio.detail = PASS, f"radio OK, firmware {fw}"
        else:
            radio.status, radio.detail = FAIL, f"RFM95W did not answer (firmware {fw})"
            radio.fixes.append("Check the RFM95W joints, its 3.3 V and NSS/RESET (D8/D4) to the SAMD21.")

        tel.rc_frames.clear()
        ser.reset_input_buffer()
        ser.write(b"SBUSTEST\n")
        pump(m, tel, 3.5)
        reply = None
        deadline = time.monotonic() + 1.5
        while time.monotonic() < deadline and reply is None:
            line = ser.readline().decode(errors="replace").strip()
            if line.startswith(("OK SBUSTEST", "ERR")):
                reply = line
    if reply is None:
        link.status = FAIL
        link.detail = f"receiver firmware {fw} has no SBUSTEST command"
        link.fixes.append("Update the receiver to rx firmware v8 or newer, then rerun.")
        return radio, link
    if reply.startswith("ERR"):
        link.status, link.detail = WARN, reply
        link.fixes.append("Turn the transmitter off and rerun.")
        return radio, link
    sent = rx_status_fields(reply).get("frames", "?")
    good, _, seen = match_test_pattern(tel.rc_frames)
    if good >= 5:
        link.status, link.detail = PASS, f"STM32 read the test pattern ({good} matching updates, {sent} frames sent)"
    elif seen:
        link.status, link.detail = FAIL, f"STM32 reads RC but values differ: {seen}"
        link.fixes.append("SBUS reaches the STM32 but is garbled: check SERIAL2 settings and the PC7 joint.")
    else:
        link.status = FAIL
        link.detail = f"receiver sent {sent} SBUS frames, STM32 saw no RC input"
        proto = tel.params.get("SERIAL2_PROTOCOL")
        if proto is not None and int(proto) != 23:
            link.fixes.append(f"SERIAL2_PROTOCOL is {int(proto)}; set it to 23 (RCIN) and reboot.")
        link.fixes.append("Open SBUS net: SAMD21 PB22 (pin 37) -> J3-30 -> STM32 PC7 (pin 64). Probe for continuity and reflow.")
    return radio, link


# --------------------------------------------------------------------------
# Report
# --------------------------------------------------------------------------

def board_uid(tel):
    v = tel.last.get("AUTOPILOT_VERSION")
    if v is None:
        return None
    return bytes(v.uid2[:12]).hex().upper() if any(v.uid2) else f"{v.uid:016X}"


def short_id(uid):
    """Short board ID to write on the board: the first 6 hex digits of the STM32 UID."""
    return uid[:6] if uid else "??????"


def board_label(tel):
    uid = board_uid(tel)
    if uid is None:
        return "unknown board"
    return f"Board {short_id(uid)}   (STM32 UID {uid})"


# Every run is appended here, so a batch of boards can be tracked by ID.
LOG_PATH = HERE / "board_test_results.csv"
LOG_COLUMNS = ["time", "board", "uid", "imu", "baro", "compass", "gps", "i2c", "rx_radio", "rx_link", "notes"]


def log_run(tel, results):
    import csv
    uid = board_uid(tel) or ""
    new_file = not LOG_PATH.exists()
    with LOG_PATH.open("a", newline="") as f:
        w = csv.writer(f)
        if new_file:
            w.writerow(LOG_COLUMNS)
        notes = "; ".join(f"{r.name.split(' (')[0]}: {r.detail}" for r in results if r.status != PASS)
        w.writerow([time.strftime("%Y-%m-%d %H:%M"), short_id(uid), uid] + [r.status for r in results] + [notes])


def print_history():
    import csv
    if not LOG_PATH.exists():
        print("No boards tested yet.")
        return
    latest, runs = {}, {}
    with LOG_PATH.open(newline="") as f:
        for row in csv.DictReader(f):
            latest[row["uid"]] = row
            runs[row["uid"]] = runs.get(row["uid"], 0) + 1
    names = ["imu", "baro", "compass", "gps", "i2c", "rx_radio", "rx_link"]
    short_ids = [short_id(u) for u in latest]
    print(f"\n{len(latest)} board(s) tested (latest result for each):\n")
    print("  board   last run          runs  " + " ".join(n.upper().ljust(8) for n in names))
    for uid, row in sorted(latest.items(), key=lambda kv: kv[1]["time"]):
        sid = short_id(uid) if short_ids.count(short_id(uid)) == 1 else uid
        cells = " ".join((row[n] if row[n] != SKIP else "----").ljust(8) for n in names)
        ok = all(row[n] == PASS for n in names)
        print(f"  {sid:<7} {row['time']:<17} {runs[uid]:>4}  {cells}{'  READY' if ok else ''}")
    print()


def print_report(results, tel, factory_image):
    marks = {PASS: "PASS", FAIL: "FAIL", WARN: "WARN", SKIP: "----"}
    print()
    print("ASCEND FC board test")
    print(f"  {board_label(tel)}")
    if not factory_image:
        print("  WARNING: the factory test image is not on this board; results are incomplete.")
        print("           Run again with --flash-test.")
    print()
    width = max(len(r.name) for r in results)
    for r in results:
        print(f"  [{marks[r.status]}] {r.name.ljust(width)}  {r.detail}")
    fixes = [(r.name, f) for r in results for f in r.fixes]
    if fixes:
        print("\nWhat to check:")
        for name, f in fixes:
            print(f"  - {name.split(' (')[0]}: {f}")
    failed = [r for r in results if r.status in (FAIL, WARN)]
    print()
    if not failed and all(r.status == PASS for r in results):
        print("Everything passed. Flash the flight image: python fc_board_test.py --flash-release")
    elif not failed:
        print("No failures, but some checks were skipped.")
    else:
        print(f"{len(failed)} check(s) need attention.")
    print()


def run_test(report_path=None):
    from pymavlink import mavutil
    M = mavutil.mavlink
    fc = one_fc_port()
    rx_ports = find_rx_ports()
    rx = rx_ports[0].device if len(rx_ports) == 1 else None
    if len(rx_ports) > 1:
        print("More than one receiver is connected; skipping the Rx test.")
    print(f"Flight controller: {fc}")
    print(f"Receiver:          {rx or 'not connected'}")
    print(f"Collecting sensor data for {COLLECT_SECONDS} s - keep the board still ...", flush=True)
    m = connect(fc)
    tel = Telemetry()
    pump(m, tel, COLLECT_SECONDS)
    factory_image = any(t.startswith("ASCEND FACTORY TEST") for t in tel.texts)

    acks = i2c_acks(tel)
    results = [check_imu(tel, M), check_baro(tel, M), check_mag(tel, M, acks), check_gps(tel, acks),
               check_i2c(acks)]
    print("Testing the receiver link ...", flush=True)
    results.extend(check_rx(m, tel, rx))

    imu_bad = results[0].status == FAIL
    baro_bad = results[1].status == FAIL
    if imu_bad and baro_bad:
        results[0].fixes.insert(0, "IMU and baro both failed. They share FILTERED-3.3V (through FB3): "
                                   "measure it at FB3 and at both chips before reworking either.")
    m.close()
    print_report(results, tel, factory_image)
    if factory_image:
        log_run(tel, results)
    if report_path:
        lines = [f"{r.status} {r.name}: {r.detail}" for r in results]
        lines += [f"  fix: {f}" for r in results for f in r.fixes]
        lines += ["", "STATUSTEXT:"] + [f"  {t}" for t in tel.texts]
        Path(report_path).write_text(board_label(tel) + "\n" + "\n".join(lines) + "\n")
        print(f"Report saved to {report_path}")
    return all(r.status in (PASS,) for r in results)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--flash-test", action="store_true", help="flash the factory test image first")
    ap.add_argument("--flash-release", action="store_true", help="flash the flight image and exit")
    ap.add_argument("--report", help="also save the report (and raw messages) to this file")
    ap.add_argument("--history", action="store_true", help="list every board tested so far and exit")
    args = ap.parse_args()
    if args.history:
        print_history()
        return 0
    if args.flash_release:
        flash(RELEASE_IMAGE)
        print("Flight image installed.")
        return 0
    if args.flash_test:
        flash(TEST_IMAGE)
    import serial
    try:
        return 0 if run_test(args.report) else 1
    except serial.SerialException:
        sys.exit("Lost the flight controller's serial port. Another app is probably using it: close "
                 "ASCEND Flight Control / QGroundControl, then run the test again.")


if __name__ == "__main__":
    sys.exit(main())
