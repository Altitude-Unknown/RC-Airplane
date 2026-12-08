"""ASCEND flight controller (Rev.2) board test.

Automatic, over the STM32's USB port: the sensor and receiver checks from
fc_board_test.py (IMU, baro, compass, I2C, GPS detected, the onboard
receiver's radio chip and its SBUS link to the STM32). They need the factory
test image, which the app offers to install. Then, with the person's help:
a GPS 3D fix, a bound transmitter driving every RC channel, the arming
button and the board's health LEDs. At the end it offers to put the flight
image back.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

from . import devices
from .channels import ChannelTracker
from .core import FAIL, PASS, SKIP, WARN, Check, Ui

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import fc_board_test as fbt  # noqa: E402

KEY = "fc"
TITLE = "Flight controller (ASCEND FC)"

RC_CHANNELS = [  # (key, label, kind)
    ("chan1_raw", "CH1 aileron", "stick"),
    ("chan2_raw", "CH2 elevator", "stick"),
    ("chan3_raw", "CH3 throttle", "stick"),
    ("chan4_raw", "CH4 rudder", "stick"),
    ("chan5_raw", "CH5 (button 8)", "switch"),
    ("chan6_raw", "CH6 (button 13)", "switch"),
]

LEDS = ["IMU", "BARO", "MAG", "GPS (blinking or solid)", "PWR"]

AUTO_IDS = ["imu", "baro", "compass", "gps", "i2c", "rx_radio", "rx_link"]


def make_checks() -> list[Check]:
    checks = [
        Check("usb", "Flight controller on USB (MAVLink)"),
        Check("image", "Factory test firmware installed"),
        Check("imu", "IMU (LSM6DSO32)"),
        Check("baro", "Barometer (MS5611)"),
        Check("compass", "Compass (MMC5983MA)"),
        Check("gps", "GPS detected"),
        Check("i2c", "I2C bus"),
        Check("rx_radio", "Onboard receiver radio chip"),
        Check("rx_link", "Receiver to STM32 SBUS link"),
        Check("gps_fix", "GPS 3D fix"),
    ]
    checks += [Check(f"rc_{i + 1}", f"{label} from a bound transmitter") for i, (_, label, _) in
               enumerate(RC_CHANNELS)]
    checks += [
        Check("arm_button", "Arming button"),
        Check("leds", "Health LEDs"),
    ]
    return checks


class Link:
    """A MAVLink connection that the test can drop and reopen."""

    def __init__(self, ui: Ui):
        self.ui = ui
        self.m = None
        self.tel = fbt.Telemetry()
        self.port = None

    def open(self, text="Plug the flight controller's STM32 USB port (USB-C) into this computer."):
        ui = self.ui
        self.close()
        ui.show("Connect the flight controller", text, ())
        while True:
            found = fbt.find_fc_ports()
            if found:
                self.port = found[0].device
                break
            if fbt.find_rx_ports():
                ui.show("Connect the flight controller",
                        "Only the receiver's USB port is showing. Unplug both cables, plug the STM32 USB port "
                        "(USB-C) in first, wait 5 s, then the receiver's if you need it.", ())
            ui.sleep(0.5)
        ui.sleep(1.5)
        try:
            self.m = fbt.connect(self.port)
        except SystemExit as exc:
            self.m = None
            return str(exc)
        except Exception as exc:
            self.m = None
            return f"could not open {self.port}: {exc}"
        self.tel = fbt.Telemetry()
        return None

    def pump(self, seconds: float):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.ui.check_stop()
            msg = self.m.recv_match(blocking=True, timeout=0.1)
            if msg is not None:
                self.tel.feed(msg)

    def close(self):
        if self.m is not None:
            try:
                self.m.close()
            except Exception:
                pass
        self.m = None


def run(ui: Ui):
    link = Link(ui)
    try:
        _run(ui, link)
    finally:
        link.close()


def _connect(ui: Ui, link: Link) -> bool:
    while True:
        ui.running("usb")
        error = link.open()
        if error is None:
            ui.set("usb", PASS, f"MAVLink heartbeat on {link.port}")
            return True
        ui.set("usb", FAIL, error, [
            "Close ASCEND Flight Control, QGroundControl or any app using the port, then try again.",
            "A blank board needs firmware first: flash it with ASCEND Flight Control."])
        if ui.ask("No heartbeat", error, ("Try again", "Stop test")) != "Try again":
            return False


def collect(ui: Ui, link: Link):
    ui.show("Reading the sensors", f"Keep the board still for {fbt.COLLECT_SECONDS} seconds ...", ())
    link.pump(fbt.COLLECT_SECONDS)


def _run(ui: Ui, link: Link):
    if not _connect(ui, link):
        ui.skip_pending("no MAVLink connection")
        return
    collect(ui, link)
    uid = fbt.board_uid(link.tel)
    ui.identify(fbt.short_id(uid), f"STM32 UID {uid or '?'}")

    factory = any(t.startswith("ASCEND FACTORY TEST") for t in link.tel.texts)
    installed_test_image = False
    if not factory:
        answer = ui.ask("Install the factory test firmware?",
                        "The board is running the flight firmware, which stops at the first missing sensor and "
                        "hides the rest. Install the factory test firmware for a full test? Parameters and "
                        "calibrations are kept.\n\nThe app offers to put the flight firmware back at the end.",
                        ("Install", "Test without it"))
        if answer == "Install":
            ui.running("image", "flashing ...")
            ui.show("Installing", "Flashing the factory test firmware. Do not unplug the board ...", ())
            link.close()
            try:
                fbt.flash(fbt.TEST_IMAGE)
            except SystemExit as exc:
                ui.set("image", FAIL, str(exc), ["Unplug and replug the board, then run the test again."])
                ui.skip_pending("flashing failed")
                return
            installed_test_image = True
            if not _connect(ui, link):
                ui.skip_pending("no MAVLink connection")
                return
            collect(ui, link)
            factory = any(t.startswith("ASCEND FACTORY TEST") for t in link.tel.texts)
    if factory:
        ui.set("image", PASS, "ASCEND FACTORY TEST image is running")
    else:
        ui.set("image", WARN, "flight firmware: sensor results may be incomplete", [
            "Run the test again and choose Install to get the full sensor report."])

    run_auto(ui, link)
    run_gps_fix(ui, link)
    run_rc(ui, link)
    if all(ui.checks[f"rc_{i + 1}"].status == PASS for i in range(len(RC_CHANNELS))):
        # A bound receiver stops its test pattern, so without its USB the
        # automatic link check cannot run; live channels prove both instead.
        if ui.checks["rx_link"].status != PASS:
            ui.set("rx_link", PASS, "carries the bound transmitter's channels to the STM32")
        if ui.checks["rx_radio"].status != PASS:
            ui.set("rx_radio", PASS, "receives the bound transmitter")
    run_arm_button(ui, link)
    run_leds(ui)
    offer_flight_image(ui, link, factory or installed_test_image)


def run_auto(ui: Ui, link: Link):
    from pymavlink import mavutil
    M = mavutil.mavlink
    for cid in AUTO_IDS:
        ui.running(cid)
    tel = link.tel
    acks = fbt.i2c_acks(tel)
    results = [fbt.check_imu(tel, M), fbt.check_baro(tel, M), fbt.check_mag(tel, M, acks),
               fbt.check_gps(tel, acks), fbt.check_i2c(acks)]
    rx_found = fbt.find_rx_ports()
    ui.show("Testing the receiver link", "Checking the onboard receiver's SBUS link to the STM32 ...", ())
    radio, sbus = fbt.check_rx(link.m, tel, rx_found[0].device if len(rx_found) == 1 else None)
    results += [radio, sbus]
    if results[0].status == FAIL and results[1].status == FAIL:
        results[0].fixes.insert(0, "IMU and baro both failed. They share FILTERED-3.3V (through FB3): measure it "
                                   "at FB3 and at both chips before reworking either.")
    for cid, r in zip(AUTO_IDS, results):
        status = r.status if r.status in (PASS, FAIL, WARN) else SKIP
        detail = r.detail
        if cid == "gps" and status == PASS:
            detail = detail.replace("detected, no fix yet (normal indoors), ", "detected, ")
        ui.set(cid, status, detail, r.fixes)


def run_gps_fix(ui: Ui, link: Link):
    ui.running("gps_fix")
    if link.tel.last.get("GPS_RAW_INT") is None and ui.checks["gps"].status != PASS:
        ui.set("gps_fix", SKIP, "the GPS was not detected")
        return
    ui.show("GPS fix", "Put the board where the GPS can see the sky (outside, or against a window), antenna up. "
                       "A first fix can take a few minutes.", ("Skip",))
    start = time.monotonic()
    while True:
        link.pump(0.5)
        g = link.tel.last.get("GPS_RAW_INT")
        fix = getattr(g, "fix_type", 0) if g else 0
        sats = getattr(g, "satellites_visible", 0) if g else 0
        names = {0: "no GPS", 1: "no fix", 2: "2D fix", 3: "3D fix"}
        ui.live("text", f"{names.get(fix, f'fix type {fix}')}, {sats} satellites, "
                        f"{int(time.monotonic() - start)} s")
        if fix >= 3:
            ui.live("clear", None)
            ui.set("gps_fix", PASS, f"3D fix with {sats} satellites in {int(time.monotonic() - start)} s")
            return
        if ui.poll() == "Skip":
            ui.live("clear", None)
            ui.set("gps_fix", SKIP if sats == 0 else WARN,
                   f"no 3D fix ({sats} satellites seen)",
                   [] if sats == 0 else ["Satellites are seen, so the GPS works; try again with a clear sky."])
            return


def _rc_values(tel):
    rc = tel.last.get("RC_CHANNELS")
    if rc is None:
        return {}, 0
    return {k: getattr(rc, k) for k, _, _ in RC_CHANNELS}, getattr(rc, "chancount", 0)


def _is_test_pattern(values):
    if not values:
        return False
    vals = [values[k] for k, _, _ in RC_CHANNELS]
    return all(abs(vals[i] - fbt.SBUS_TEST_US[i]) <= fbt.SBUS_TOLERANCE_US for i in (2, 4, 5))


def run_rc(ui: Ui, link: Link):
    ids = [f"rc_{i + 1}" for i in range(len(RC_CHANNELS))]
    for cid in ids:
        ui.running(cid)
    ui.show("Bound transmitter", "Switch on the transmitter bound to this flight controller (nothing held, "
                                 "throttle low).", ("Skip",))
    # Wait for live, non-test-pattern RC from a transmitter.
    while True:
        link.pump(0.5)
        values, count = _rc_values(link.tel)
        if values and count >= 6 and not _is_test_pattern(values):
            break
        if _is_test_pattern(values):
            ui.show("Bind the receiver",
                    "The onboard receiver is not bound (it is sending its test pattern).\n\n"
                    "1. Switch the transmitter off.\n"
                    "2. Hold the board's BIND button and press its RST button (or replug the board); release BIND "
                    "when the BLINK LED flashes.\n"
                    "3. Hold Bind (6) on the transmitter and switch it on; wait for the receiver to confirm.\n"
                    "4. Switch the transmitter off and on again normally.", ("Skip",))
        if ui.poll() == "Skip":
            for cid in ids:
                ui.set(cid, SKIP, "skipped")
            return
    tracker = ChannelTracker(RC_CHANNELS)
    ui.show("Move the sticks", "Move both sticks to every corner, then press Ch5 (8) and Ch6 (13).", ("Done",))
    while True:
        link.pump(0.1)
        values, _ = _rc_values(link.tel)
        tracker.feed(values)
        ui.live("sticks", tracker.live())
        if tracker.all_ok():
            ui.sleep(0.5)
            break
        if ui.poll() == "Done":
            break
    ui.live("clear", None)
    for cid, (k, _, _) in zip(ids, RC_CHANNELS):
        status, detail, fixes = tracker.result(
            k, "Check that channel on the transmitter first (run the transmitter test).")
        ui.set(cid, status, detail, fixes)


def run_arm_button(ui: Ui, link: Link):
    from pymavlink import mavutil
    M = mavutil.mavlink
    ui.running("arm_button")
    rc_ok = all(ui.checks[f"rc_{i}"].status == PASS for i in (1, 2, 3, 4))
    if not rc_ok:
        ui.set("arm_button", SKIP, "needs a working bound transmitter")
        return
    seen = set(link.tel.texts)
    ui.show("Arming button", "Remove any propeller. With the throttle low, hold the board's ARM button for "
                             "2 seconds.\n\nThe board may refuse to arm (for example before calibration); that is "
                             "fine, the test only needs to see the press.", ("Skip",))
    end = time.monotonic() + 60
    while time.monotonic() < end:
        link.pump(0.3)
        hb = link.tel.last.get("HEARTBEAT")
        armed = bool(hb and hb.base_mode & M.MAV_MODE_FLAG_SAFETY_ARMED)
        new = [t for t in link.tel.texts if t not in seen]
        tried = [t for t in new if t.startswith(("Arm", "PreArm", "Throttle armed"))]
        if armed:
            link.m.mav.command_long_send(link.m.target_system, link.m.target_component,
                                         M.MAV_CMD_COMPONENT_ARM_DISARM, 0, 0, 0, 0, 0, 0, 0, 0)
            ui.set("arm_button", PASS, "the button armed the board (disarmed again by the app)")
            return
        if tried:
            ui.set("arm_button", PASS, f"button read; arming refused: {tried[-1]}")
            return
        if ui.poll() == "Skip":
            ui.set("arm_button", SKIP, "skipped")
            return
    ui.set("arm_button", FAIL, "no arming attempt in 60 s", [
        "Check the ARM button and its PC10 joint (MCU pin 78).",
        "The button only works in MANUAL or FBWA with the throttle at zero and a live transmitter."])


def run_leds(ui: Ui):
    ui.running("leds")
    ui.show("Health LEDs", "Look at the board's LEDs. Click each one that is lit, then press Done.\n"
                           "IMU, BARO and MAG light when that sensor is healthy; GPS blinks with a 3D fix and goes "
                           "solid when ready to arm.", ("Done", "Skip"))
    ui.live("checklist", LEDS)
    choice = ui.choice()
    ui.live("clear", None)
    button = choice.get("button") if isinstance(choice, dict) else choice
    if button == "Skip":
        ui.set("leds", SKIP, "skipped")
        return
    marked = set(choice.get("marked", [])) if isinstance(choice, dict) else set()
    off = [LEDS[i].split(" ")[0] for i in range(len(LEDS)) if i not in marked]
    if not off:
        ui.set("leds", PASS, "all lit")
        return
    fixes = []
    for name in off:
        sensor = {"IMU": "imu", "BARO": "baro", "MAG": "compass", "GPS": "gps_fix"}.get(name)
        if sensor and ui.checks[sensor].status != PASS:
            fixes.append(f"{name}: expected off, because that check did not pass.")
        else:
            fixes.append(f"{name}: check the LED's orientation, its resistor and joints.")
    ui.set("leds", FAIL, "not lit: " + ", ".join(off), fixes)


def offer_flight_image(ui: Ui, link: Link, test_image_on: bool):
    if not test_image_on:
        return
    answer = ui.ask("Put the flight firmware back?",
                    "The factory test firmware is NOT FOR FLIGHT. Install the flight firmware now? "
                    "Parameters and calibrations are kept.", ("Install flight firmware", "Leave the test firmware"))
    if answer != "Install flight firmware":
        ui.log("The factory test firmware is still on this board. It is not for flight.")
        return
    link.close()
    ui.show("Installing", "Flashing the flight firmware. Do not unplug the board ...", ())
    try:
        fbt.flash(fbt.RELEASE_IMAGE)
        ui.log("Flight firmware installed.")
    except SystemExit as exc:
        ui.log(f"Installing the flight firmware failed: {exc}. Install it with ASCEND Flight Control.")


run_safely = run
