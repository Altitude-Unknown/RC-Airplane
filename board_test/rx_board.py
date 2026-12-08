"""Receiver (Rx V4/V5) board test over the receiver's USB port.

Automatic: the receiver answers, firmware version, LoRa radio chip. With a
transmitter switched on: it hears packets, it is bound (or gets bound), and
the servo outputs follow the sticks and the CH5/CH6 buttons (rx firmware v9
reports its output pulses). Last, the person marks each servo output that
really moves a servo.
"""
from __future__ import annotations

import re
import time

from . import devices
from .channels import ChannelTracker
from .core import FAIL, PASS, SKIP, WARN, Check, Ui

KEY = "rx"
TITLE = "Receiver (Rx V5)"

OUTPUTS = [  # (key, label, kind, board pin)
    ("thr", "Throttle output", "stick", "A0"),
    ("ail", "Aileron output", "stick", "A1"),
    ("ele", "Elevator output", "stick", "A2"),
    ("rud", "Rudder output", "stick", "A3"),
    ("ch5", "CH5 output", "switch", "D21"),
    ("ch6", "CH6 output", "switch", "D20"),
]


def make_checks() -> list[Check]:
    checks = [
        Check("usb", "Receiver answers on USB"),
        Check("firmware", "Firmware v9 or newer"),
        Check("radio_chip", "LoRa radio chip (RFM95)"),
        Check("receive", "Hears a transmitter"),
        Check("bind", "Bound to the transmitter"),
    ]
    checks += [Check(f"out_{k}", f"{label} follows the transmitter") for k, label, _, _ in OUTPUTS]
    checks += [Check("servos", "Servo outputs move servos")]
    return checks


def firmware_version(status: dict) -> int | None:
    m = re.match(r"rx-v(\d+)", status.get("firmware", ""))
    return int(m.group(1)) if m else None


def parse_outputs(status: dict):
    parts = status.get("out", "").split(",")
    if len(parts) != 6:
        return None
    try:
        return dict(zip([k for k, *_ in OUTPUTS], (int(x) for x in parts)))
    except ValueError:
        return None


class Receiver:
    def __init__(self, ui: Ui):
        self.ui = ui
        self.dev = None
        self.port = None

    def connect(self, text: str, buttons=()):
        self.close()
        ui = self.ui
        ui.show("Connect the receiver", text, buttons)
        while True:
            found = devices.rx_ports()
            if found and not devices.fc_ports():
                self.port = found[0]
                break
            if found and devices.fc_ports():
                ui.show("This is a flight controller",
                        "A flight controller is connected. Choose Flight controller to test it, or plug in a "
                        "receiver instead.", buttons)
            choice = ui.poll()
            if choice:
                return choice
            ui.sleep(0.5)
        end = time.monotonic() + 6
        while time.monotonic() < end:
            try:
                self.dev = devices.LineDevice(self.port.device)
                if self.status():
                    return self.port
                self.dev.close()
            except Exception:
                pass
            self.dev = None
            ui.sleep(0.5)
        return None

    def status(self) -> dict:
        try:
            return devices.fields(self.dev.command("STATUS", "STATUS", timeout=1.5)) if self.dev else {}
        except Exception:
            return {}

    def close(self):
        if self.dev:
            self.dev.close()
        self.dev = None


def run(ui: Ui):
    rx = Receiver(ui)
    try:
        _run(ui, rx)
    finally:
        rx.close()


def _run(ui: Ui, rx: Receiver):
    port = rx.connect("Plug the receiver's USB port into this computer.")
    ui.running("usb")
    if port is None:
        ui.set("usb", FAIL, "on USB but does not answer STATUS", [
            "Flash the receiver firmware with the RC Configurator, then test again."])
        ui.skip_pending("receiver did not answer")
        return
    ui.identify(devices.short_serial(port), f"USB serial {port.serial_number or '?'}")
    st = rx.status()
    ui.set("usb", PASS, f"answered on {port.device}")

    version = firmware_version(st)
    if version is None or version < 8:
        ui.set("firmware", FAIL, f"firmware {st.get('firmware', 'unknown')}", [
            "Update the receiver with the RC Configurator, then test again."])
    elif version < 9:
        ui.set("firmware", WARN, f"{st['firmware']}: cannot report its outputs", [
            "Update the receiver with the RC Configurator to check the outputs automatically."])
    else:
        ui.set("firmware", PASS, st["firmware"])

    if st.get("radio") == "OK":
        ui.set("radio_chip", PASS, "RFM95 answered at startup")
    else:
        ui.set("radio_chip", FAIL, "RFM95 did not answer at startup", [
            "Check the RFM95 joints, its 3.3 V, and NSS/RESET (D8/D4) to the SAMD21."])
        ui.skip_pending("the radio chip failed")
        return

    if not run_receive(ui, rx):
        ui.skip_pending("no transmitter heard")
        return
    if not run_bind(ui, rx):
        ui.skip_pending("not bound")
        return
    if version is not None and version >= 9:
        run_outputs(ui, rx)
    else:
        for k, *_ in OUTPUTS:
            ui.set(f"out_{k}", SKIP, "needs receiver firmware v9")
    run_servos(ui)


def run_receive(ui: Ui, rx: Receiver) -> bool:
    ui.running("receive")
    ui.show("Switch on a transmitter", "Switch on a transmitter normally (nothing held, throttle low), "
                                       "within a few meters of the receiver.", ("Skip",))
    start = int(rx.status().get("rx", 0))
    end = time.monotonic() + 60
    while time.monotonic() < end:
        ui.sleep(1)
        if ui.poll() == "Skip":
            ui.set("receive", SKIP, "skipped")
            return False
        st = rx.status()
        got = int(st.get("rx", 0)) - start
        if got >= 20:
            ui.set("receive", PASS, f"{got} packets, signal {st.get('rssi', '?')} dBm")
            return True
    ui.set("receive", FAIL, "heard no packets in 60 s", [
        "Is the transmitter on normally (solid LED)? Try a transmitter that works with another receiver.",
        "Check the receiver's antenna and the RFM95's antenna pin joint."])
    return False


def run_bind(ui: Ui, rx: Receiver) -> bool:
    ui.running("bind")
    for _attempt in range(3):
        st = rx.status()
        before = int(st.get("accepted", 0))
        ui.sleep(1.5)
        st = rx.status()
        if int(st.get("accepted", 0)) - before >= 5:
            ui.set("bind", PASS, f"bound (code {st.get('stored')}), accepting packets")
            return True
        if st.get("stored", "0") != "0":
            why = "bound to a different transmitter (packets are rejected)"
        else:
            why = "not bound yet"
        answer = ui.ask("Bind the receiver",
                        f"The receiver is {why}.\n\n"
                        "1. Switch the transmitter off.\n"
                        "2. Hold the receiver's Bind button (D10) and press its reset button (or replug its USB); "
                        "release when it blinks.\n"
                        "3. Hold Bind (6) on the transmitter and switch it on. Wait for the receiver to confirm.\n"
                        "4. Switch the transmitter off and on again normally.\n\nThen press Check.",
                        ("Check", "Skip"))
        if answer != "Check":
            ui.set("bind", SKIP, "skipped")
            return False
        if not rx.status():
            port = rx.connect("Plug the receiver's USB back in.", ("Skip",))
            if isinstance(port, str) or port is None:
                ui.set("bind", SKIP, "receiver not reconnected")
                return False
    ui.set("bind", FAIL, "never accepted the transmitter's packets", [
        "Repeat the bind steps; check the receiver's Bind button (D10) works.",
        "Make sure the transmitter is a Master (a Student radio does not transmit)."])
    return False


def run_outputs(ui: Ui, rx: Receiver):
    tracker = ChannelTracker([(k, label, kind) for k, label, kind, _ in OUTPUTS])
    for k, *_ in OUTPUTS:
        ui.running(f"out_{k}")
    ui.show("Move the sticks", "Move both sticks to every corner, then press Ch5 (8) and Ch6 (13) on the "
                               "transmitter. The receiver arms when the throttle has been low for a moment.",
            ("Done",))
    while True:
        values = parse_outputs(rx.status())
        if values:
            tracker.feed(values)
            ui.live("sticks", tracker.live())
        if tracker.all_ok():
            ui.sleep(0.5)
            break
        if ui.poll() == "Done":
            break
        ui.sleep(0.05)
    ui.live("clear", None)
    for k, label, kind, _ in OUTPUTS:
        status, detail, fixes = tracker.result(
            k, "The receiver did not change this output: check the transmitter's stick/button first.")
        ui.set(f"out_{k}", status, detail, fixes)


def run_servos(ui: Ui):
    ui.running("servos")
    items = [f"{label.replace(' output', '')}  ({pin})" for _, label, _, pin in OUTPUTS]
    ui.show("Servo outputs", "Plug a servo into each output in turn (power the servo rail as in the airplane) "
                             "and move the stick or press the button for that channel.\n"
                             "Click each output whose servo moves, then press Done.", ("Done", "Skip"))
    ui.live("checklist", items)
    choice = ui.choice()
    ui.live("clear", None)
    button = choice.get("button") if isinstance(choice, dict) else choice
    if button == "Skip":
        ui.set("servos", SKIP, "skipped")
        return
    marked = set(choice.get("marked", [])) if isinstance(choice, dict) else set()
    missing = [OUTPUTS[i] for i in range(len(OUTPUTS)) if i not in marked]
    if not missing:
        ui.set("servos", PASS, "all six outputs moved a servo")
    else:
        names = ", ".join(label.replace(" output", "") for _, label, _, _ in missing)
        ui.set("servos", FAIL, f"no movement on: {names}",
               [f"{label.replace(' output', '')}: check the {pin} joint and that output's signal pin and header."
                for _, label, _, pin in missing])


run_safely = run
