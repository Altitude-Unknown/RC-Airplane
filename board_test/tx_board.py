"""Transmitter (Tx V3) board test.

Automatic, in Config Mode over the M0's USB port: the M0 answers, firmware,
ESP32 link (the M0 waits for the ESP32's role at power-up), FRAM, LoRa radio
chip and display. Then the person confirms the display and speaker, moves
both sticks and presses every button. Then, optionally, switches on normally
next to a receiver on USB to prove the radio transmits, and last restarts in
simulator mode for the Bluetooth check (simulator mode turns the radio off).
When the ESP32's USB port is plugged in, the app reads the transmitter's mode
from it and waits for the right one before each of those two checks.
"""
from __future__ import annotations

import json
import time

from . import devices
from .core import FAIL, PASS, SKIP, WARN, Check, Ui

KEY = "tx"
TITLE = "Transmitter (Tx V3)"

ADC_FULL = 1023
THROTTLE_LOCK_US = 1060          # UNLOCK_THRESH_US in flight_core.h
SELFTEST_TIMEOUT = 10            # radio init + display start take well under a second

# (bit in the IO reply, card number, name, M0 pin)
BUTTONS = [
    (0, 6, "Bind", "D9"),
    (1, 4, "Rudder Left Trim", "A4"),
    (2, 5, "Rudder Right Trim", "D12"),
    (3, 12, "Aileron Left Trim", "D1"),
    (4, 11, "Aileron Right Trim", "D5"),
    (5, 14, "Elevator Down Trim", "D2"),
    (6, 15, "Elevator Up Trim", "D0"),
    (7, 13, "Ch6", "D7"),
    (8, 8, "Ch5 / Trainer", "D10"),
]

# (IO key, name, where, M0 pin)
STICKS = [
    ("thr", "Throttle", "left stick, up/down", "A3"),
    ("rud", "Rudder", "left stick, left/right", "A0"),
    ("ail", "Aileron", "right stick, left/right", "A1"),
    ("ele", "Elevator", "right stick, up/down", "A2"),
]


def make_checks() -> list[Check]:
    checks = [
        Check("usb", "M0 answers on USB (Config Mode)"),
        Check("firmware", "Firmware supports the board test"),
        Check("esp_link", "ESP32 to M0 link"),
        Check("storage", "FRAM model storage"),
        Check("radio_chip", "LoRa radio chip (RFM95)"),
        Check("display", "Display (OLED)"),
        Check("speaker", "Speaker"),
    ]
    checks += [Check(f"stick_{k}", f"{name} stick") for k, name, _, _ in STICKS]
    checks += [Check(f"button_{bit}", f"Button {num}: {name}") for bit, num, name, _ in BUTTONS]
    checks += [
        Check("radio_tx", "Radio transmits (needs a receiver on USB)"),
        Check("bluetooth", "Bluetooth (ESP32)"),
    ]
    return checks


# ---------------------------------------------------------------------------
# Pure evaluation (unit tested)
# ---------------------------------------------------------------------------

def parse_io(line: str | None):
    f = devices.fields(line)
    try:
        return {k: int(f[k]) for k in ("thr", "ail", "ele", "rud", "btn")}
    except (KeyError, ValueError):
        return None


def throttle_us_at(raw: int) -> int:
    """Throttle pulse for a raw reading with the default (inverted) calibration."""
    t = 1.0 - raw / ADC_FULL
    return int(round(1000 + t * 1000))


def evaluate_stick(key: str, lo: int, hi: int, pin: str):
    span = hi - lo
    fixes = []
    if span < 60:
        level = (lo + hi) // 2
        detail = f"did not move (reads {level})"
        if level <= 10 or level >= ADC_FULL - 10:
            fixes.append(f"It reads the end of the range all the time: the pot's wiper or its 3.3 V/GND is open. "
                         f"Check the gimbal plug and the {pin} joint.")
        else:
            fixes.append(f"Check the gimbal plug is seated, then the pot and the {pin} joint.")
        return FAIL, detail, fixes
    if span < 0.6 * ADC_FULL:
        fixes.append("Move the stick right into every corner. If the range really is this small, the pot gear is "
                     "slipping or the gimbal is the wrong type.")
        return FAIL, f"moved only {lo}-{hi} of 0-{ADC_FULL}", fixes
    if key == "thr" and throttle_us_at(hi) > THROTTLE_LOCK_US:
        fixes.append(f"With the stick down the throttle reads {throttle_us_at(hi)} us; above {THROTTLE_LOCK_US} us "
                     "the transmitter locks at power-up (fast blink + tone). Re-seat the throttle pot gear so the "
                     "bottom reaches the end of the pot.")
        return FAIL, f"range {lo}-{hi}: the bottom does not reach low throttle", fixes
    if lo > 80 or hi < ADC_FULL - 80:
        fixes.append(f"The firmware expects about 0-{ADC_FULL}, so this stick will not reach full travel. Re-seat "
                     "the pot gear in the gimbal, and note the endpoints.")
        return WARN, f"range {lo}-{hi} (short of 0-{ADC_FULL})", fixes
    return PASS, f"range {lo}-{hi}", fixes


class StickTracker:
    def __init__(self):
        self.lo = {k: None for k, *_ in STICKS}
        self.hi = {k: None for k, *_ in STICKS}
        self.now = {k: None for k, *_ in STICKS}

    def feed(self, io: dict):
        for k, *_ in STICKS:
            v = io[k]
            self.now[k] = v
            self.lo[k] = v if self.lo[k] is None else min(self.lo[k], v)
            self.hi[k] = v if self.hi[k] is None else max(self.hi[k], v)

    def result(self, key: str):
        pin = next(p for k, _, _, p in STICKS if k == key)
        if self.lo[key] is None:
            return FAIL, "no readings", [f"Check the {pin} joint."]
        return evaluate_stick(key, self.lo[key], self.hi[key], pin)

    def done(self, key: str) -> bool:
        return self.result(key)[0] == PASS


class ButtonTracker:
    """A button passes once it is seen pressed and then released."""

    def __init__(self):
        self.stuck = set()
        self.pressed = set()
        self.done = set()
        self.first = True
        self.now = 0

    def feed(self, mask: int):
        self.now = mask
        for bit, *_ in BUTTONS:
            down = bool(mask & (1 << bit))
            if self.first and down:
                self.stuck.add(bit)
                continue
            if bit in self.stuck:
                if not down:
                    self.stuck.discard(bit)
                continue
            if down:
                self.pressed.add(bit)
            elif bit in self.pressed:
                self.done.add(bit)
        self.first = False

    def state(self, bit: int) -> str:
        if bit in self.done:
            return "done"
        if self.now & (1 << bit):
            return "stuck" if bit in self.stuck else "pressed"
        return "idle"

    def result(self, bit: int):
        num, name, pin = next((n, nm, p) for b, n, nm, p in BUTTONS if b == bit)
        if bit in self.done:
            return PASS, "pressed and released", []
        if bit in self.stuck:
            return FAIL, "reads pressed all the time", [
                f"The switch is shorted or stuck: check button {num} and the {pin} line for a short to GND."]
        if bit in self.pressed:
            return FAIL, "pressed but never released", [f"Button {num} sticks: check the switch."]
        return FAIL, "never seen pressed", [f"Check button {num}'s switch joints and the {pin} joint on the M0."]


# ---------------------------------------------------------------------------
# The test
# ---------------------------------------------------------------------------

BOOTLOADER_FIXES = [
    "No status LED and the Tx only appears on USB after a double-tap of reset: the firmware waits forever for the "
    "32.768 kHz crystal (PA00/PA01, M0 pins 1-2). Reflow the crystal and its two load capacitors.",
    "If it was put in the bootloader on purpose, flash the transmitter firmware with the RC Configurator.",
]

SILENT_FIXES = [
    "It is not in Config Mode: switch off, hold Bind (6) + Aileron Right Trim (11), switch on.",
    "In Config Mode the M0 first waits for the ESP32 to report its role, so a stopped ESP32 or an open M0-ESP32 "
    "UART (PB22/PB23) leaves it silent here. Plug in the ESP32 USB port (10) instead: if no port appears, or it "
    "only appears with BOOT held while tapping RESET, the ESP32 firmware is not running. Flash it with the RC "
    "Configurator; if it still does not appear after flashing, check the ESP32's 3.3 V and GND joints and caps "
    "(it browns out when its radio starts).",
    "Still nothing: reflash the transmitter (M0) with the RC Configurator.",
]

CONFIG_HOW = ("Switch the transmitter off. Hold Bind (6) and Aileron Right Trim (11), then plug the M0 USB "
              "port (9) into this computer and switch on. Keep holding until the LED blinks slowly.")


def wait_for_port(ui: Ui, finder, title: str, text: str, buttons=("Skip",), timeout=None):
    ui.show(title, text, buttons)
    end = None if timeout is None else time.monotonic() + timeout
    while True:
        found = finder()
        if found:
            return found[0]
        choice = ui.poll()
        if choice:
            return choice
        if end and time.monotonic() > end:
            return None
        ui.sleep(0.5)


def open_config(ui: Ui, port, timeout: float = 6):
    """Open the M0 and wait for PONG. Returns a LineDevice or None."""
    dev = None
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        try:
            if dev is None:
                dev = devices.LineDevice(port.device)
            if dev.command("PING", "PONG", timeout=0.8):
                return dev
        except Exception:
            if dev:
                dev.close()
            dev = None
        ui.sleep(0.3)
    if dev:
        dev.close()
    return None


def run(ui: Ui):
    port = wait_for_port(ui, devices.tx_ports, "Connect the transmitter", CONFIG_HOW, buttons=())
    sid = devices.short_serial(port)
    ui.identify(sid, f"USB serial {port.serial_number or '?'}")

    ui.running("usb", port.device)
    dev = open_config(ui, port)
    if dev is None:
        dev, port = wait_for_config_mode(ui, port)
        if dev is None:
            return
    ui.set("usb", PASS, f"answered on {port.device}")

    try:
        role = run_config_checks(ui, dev)
        run_sticks(ui, dev)
        run_buttons(ui, dev)
    finally:
        dev.close()
    # Radio first: simulator mode (for Bluetooth) switches the radio off.
    run_radio_tx(ui, role)
    run_bluetooth(ui)


NOT_CONFIG_TEXT = {
    "CONFIG": "The transmitter reports Config Mode, but its M0 USB port (9) does not answer. Check the cable "
              "is in port 9 (not only port 10).",
    "OFF": "The transmitter is off.",
}


def wait_for_config_mode(ui: Ui, port):
    """The M0 is on USB but silent: usually the transmitter was switched on in another mode.

    Waits, without failing anything, until the M0 answers in Config Mode. The
    ESP32's USB port, if plugged in, says which mode it is in. Fails only for
    the bootloader, or when the person says it is in Config Mode and still
    silent. Returns (LineDevice, port), or (None, None) when stopped.
    """
    reader = EspModeReader()
    probed = None        # the port already checked for the bootloader
    shown = None
    try:
        while True:
            found = devices.tx_ports()
            port = found[0] if found else None
            if port is None:
                probed = None
            elif probed != port.device:
                probed = port.device
                if devices.samba_version(port.device):
                    ui.set("usb", FAIL, "the M0 is in its bootloader, not running the transmitter firmware",
                           BOOTLOADER_FIXES)
                    choice = ui.ask("The M0 does not answer",
                                    "The transmitter is in its bootloader (the RCTXBOOT drive), so the firmware "
                                    "is not running.\n\nIf it only ever shows up after a double-tap of reset, the "
                                    "firmware never starts: reflow the 32.768 kHz crystal (PA00/PA01) and its two "
                                    "load capacitors. Otherwise flash it with the RC Configurator.\n\nThen: " +
                                    CONFIG_HOW + "\n\nThen press Try again.", ("Try again", "Stop test"))
                    if choice != "Try again":
                        ui.skip_pending("M0 did not answer")
                        return None, None
                    ui.running("usb", "waiting for Config Mode")
                    probed, shown = None, None
                    continue
            mode = reader.read()
            if mode in (None, "CONFIG", "OFF"):
                where = NOT_CONFIG_TEXT.get(mode, "The transmitter is not answering, so it is probably not in "
                                                  "Config Mode.")
            else:
                where = f"The transmitter is {MODE_WORDS.get(mode, mode)}, not in Config Mode."
            text = where + "\n\n" + CONFIG_HOW + "\n\nThe test goes on by itself when it answers."
            if (text, mode) != shown:
                ui.show("Waiting for Config Mode", text, ("It is in Config Mode", "Stop test"))
                shown = (text, mode)
            choice = ui.poll()
            if choice == "Stop test":
                ui.set("usb", SKIP, "the transmitter was not started in Config Mode")
                ui.skip_pending("not started in Config Mode")
                return None, None
            if choice == "It is in Config Mode":
                ui.set("usb", FAIL, "the M0 is on USB but does not answer in Config Mode", SILENT_FIXES)
                choice = ui.ask("The M0 does not answer",
                                "The transmitter is in Config Mode but its M0 does not answer. See What to fix: "
                                "the M0 waits for the ESP32 first.\n\nPress Try again after a fix.",
                                ("Try again", "Stop test"))
                if choice != "Try again":
                    ui.skip_pending("M0 did not answer")
                    return None, None
                ui.running("usb", "waiting for Config Mode")
                shown = None
                continue
            if port is not None:
                dev = open_config(ui, port, timeout=1.5)
                if dev:
                    return dev, port
            ui.sleep(0.5)
    finally:
        reader.close()


def run_config_checks(ui: Ui, dev) -> str:
    """The automatic Config Mode checks. Returns the ESP32's role."""
    ui.running("firmware")
    info_line = dev.command("INFO", "{", timeout=2)
    try:
        info = json.loads(info_line) if info_line else {}
    except ValueError:
        info = {}
    role = info.get("radio_role", "?")

    if not info.get("board_test"):
        ui.set("firmware", FAIL, "this firmware has no board-test commands", [
            "Update the transmitter with the RC Configurator (firmware 2026.12.8.1 or newer), then test again."])
        # Older firmware still tells us the storage and the ESP32 role.
        storage = info.get("storage")
        ui.set("storage", PASS if storage == "fram" else FAIL, f"storage: {storage or 'unknown'}",
               [] if storage == "fram" else ["The FRAM did not answer on I2C: check the FRAM chip's joints."])
        set_esp_link(ui, role)
        for cid in ("radio_chip", "display"):
            ui.set(cid, SKIP, "needs newer firmware")
        run_speaker(ui, dev)
        ui.skip_pending("needs newer firmware")
        raise_stop_after_old_firmware(ui)
    ui.set("firmware", PASS, f"protocol {info.get('proto', '?')}, role {role}")

    ui.running("radio_chip")
    st = devices.fields(dev.command("SELFTEST", "SELFTEST", timeout=SELFTEST_TIMEOUT))
    if not st:
        # SELFTEST starts the radio, then the display. No reply means one of
        # them stalled; INFO still gives the storage and the ESP32's role.
        alive = dev.command("PING", "PONG", timeout=2) is not None
        detail = ("SELFTEST did not finish (the M0 still answers)" if alive
                  else "the M0 stopped answering during SELFTEST")
        ui.set("radio_chip", FAIL, detail, [
            "SELFTEST checks the radio first, then the display; one of them stalled. Check the RFM95 joints "
            "(SCK/MOSI/MISO, CS D8, RST D4, DIO0 D3, 3.3 V, GND) and the display header (SDA/SCL, 3.3 V, GND).",
            "Power-cycle the transmitter into Config Mode and test again."])
        storage = info.get("storage")
        if storage == "fram":
            ui.set("storage", PASS, "models are stored in FRAM (from INFO)")
        else:
            ui.set("storage", FAIL, f"FRAM not found (using {storage or 'unknown'})", [
                "Check the FRAM chip's joints and its SDA/SCL, 3.3 V and GND."])
        set_esp_link(ui, role)
    else:
        if st.get("radio") == "OK":
            ui.set("radio_chip", PASS, "RFM95 answered and was put to sleep")
        else:
            ui.set("radio_chip", FAIL, "RFM95 did not answer", [
                "Check the RFM95 joints: SPI (SCK/MOSI/MISO), CS D8, RST D4, DIO0 D3, 3.3 V and GND.",
                "In normal mode this shows as two short flashes and a pause."])
        storage = st.get("storage")
        if storage == "fram":
            ui.set("storage", PASS, "models are stored in FRAM")
        else:
            ui.set("storage", FAIL, f"FRAM not found (using {storage})", [
                "Check the FRAM chip's joints and its SDA/SCL, 3.3 V and GND."])
        role = st.get("esp_role", role)
        set_esp_link(ui, role)

    run_display(ui, st)
    run_speaker(ui, dev)
    return role


class _OldFirmware(Exception):
    pass


def raise_stop_after_old_firmware(ui):
    raise _OldFirmware()


def set_esp_link(ui: Ui, role: str):
    if role in ("MASTER", "STUDENT"):
        ui.set("esp_link", PASS, f"ESP32 reported role {role}")
    elif role == "UNCONFIGURED":
        ui.set("esp_link", WARN, "ESP32 answered, but no role is set", [
            "Set the transmitter to Master or Student in the RC Configurator."])
    elif role == "NONE":
        # Firmware with the start-up timeout: the ESP32 never answered, so the
        # radio flies solo (three falling beeps, LED blinking off twice every 2 s).
        ui.set("esp_link", FAIL, "the ESP32 did not answer at power-up (buddy link fault)", [
            "The transmitter still flies, but without the buddy box.",
            "Check the M0-ESP32 UART: M0 pin 37 (PB22, TX) to ESP32 GPIO20, and M0 pin 38 (PB23, RX) "
            "to ESP32 GPIO21. Also check that the ESP32 has firmware."])
    else:
        ui.set("esp_link", FAIL, f"ESP32 role unknown ({role})", [
            "Check the M0-ESP32 UART joints (PB22/PB23) and that the ESP32 has firmware."])


def run_display(ui: Ui, st: dict):
    if not st:
        ui.set("display", SKIP, "no SELFTEST reply")
        return
    if st.get("oled") != "OK":
        ui.set("display", FAIL, "the display does not answer at I2C 0x3D", [
            "Check the display header joints, its 3.3 V and GND, and SDA/SCL."])
        return
    ui.running("display")
    answer = ui.ask("Display", "Does the transmitter's screen show BOARD TEST?", ("Yes", "No"))
    if answer == "Yes":
        ui.set("display", PASS, "shows the test text")
    else:
        ui.set("display", FAIL, "answers on I2C but shows nothing", [
            "Check the display's header joints and that its ribbon is not cracked; then replace the display."])


def run_speaker(ui: Ui, dev):
    ui.running("speaker")
    while True:
        dev.command("BEEP STOP", "OK", timeout=1)
        dev.command("BEEP FIVE_MIN", ("OK", "BUSY"), timeout=1)
        answer = ui.ask("Speaker", "Listen: the transmitter plays the five-minute alarm.\n\nDid you hear it?",
                        ("Yes", "No", "Play again"))
        if answer != "Play again":
            break
    if answer == "Yes":
        ui.set("speaker", PASS, "alarm heard")
    else:
        ui.set("speaker", FAIL, "no sound", ["Check the speaker's joints and the D11 line to it."])


def poll_io(dev):
    return parse_io(dev.command("IO", "IO", timeout=0.5))


def run_sticks(ui: Ui, dev):
    tracker = StickTracker()
    for k, *_ in STICKS:
        ui.running(f"stick_{k}")
    ui.show("Sticks", "Move both sticks all the way into every corner, a few slow circles each.\n"
                      "Each bar turns green once its stick has reached both ends.", ("Done",))
    misses = 0
    while True:
        io = poll_io(dev)
        if io is None:
            misses += 1
            if misses > 20:
                break
        else:
            misses = 0
            tracker.feed(io)
            ui.live("sticks", [
                {"label": f"{name} ({where})", "now": tracker.now[k], "lo": tracker.lo[k], "hi": tracker.hi[k],
                 "max": ADC_FULL, "ok": tracker.done(k)} for k, name, where, _ in STICKS])
        if all(tracker.done(k) for k, *_ in STICKS):
            ui.sleep(0.5)
            break
        if ui.poll() == "Done":
            break
        ui.sleep(0.04)
    ui.live("clear", None)
    for k, *_ in STICKS:
        status, detail, fixes = tracker.result(k)
        ui.set(f"stick_{k}", status, detail, fixes)


def run_buttons(ui: Ui, dev):
    tracker = ButtonTracker()
    for bit, *_ in BUTTONS:
        ui.running(f"button_{bit}")
    ui.show("Buttons", "Press and release every button once. Each tile turns green.\n"
                       "Numbers match the quick reference card.", ("Done",))
    misses = 0
    while True:
        io = poll_io(dev)
        if io is None:
            misses += 1
            if misses > 20:
                break
        else:
            misses = 0
            tracker.feed(io["btn"])
            ui.live("buttons", [{"label": f"{num}  {name}", "state": tracker.state(bit)}
                                for bit, num, name, _ in BUTTONS])
        if len(tracker.done) == len(BUTTONS):
            ui.sleep(0.4)
            break
        if ui.poll() == "Done":
            break
        ui.sleep(0.04)
    ui.live("clear", None)
    for bit, *_ in BUTTONS:
        status, detail, fixes = tracker.result(bit)
        ui.set(f"button_{bit}", status, detail, fixes)


# ---------------------------------------------------------------------------
# Transmitter mode, read from the ESP32
# ---------------------------------------------------------------------------
# The M0 tells the ESP32 its mode every 500 ms (MODE FLIGHT/CONFIG/SIMULATOR/
# SETUP/BIND); the ESP32's STATUS reports it with its age. An older report
# means the M0 is off or has stopped talking to the ESP32.

MODE_FRESH_MS = 1500
MODE_WORDS = {
    "FLIGHT": "switched on normally",
    "SIMULATOR": "in simulator mode",
    "CONFIG": "in Config Mode",
    "BIND": "in bind mode",
    "SETUP": "in display setup",
    "OFF": "off (the ESP32 hears nothing from the M0)",
}


def mode_from_status(st: dict) -> str | None:
    """The M0's mode from an ESP32 STATUS, 'OFF' if the report is stale, or None."""
    if not st or "mode" not in st:
        return None
    try:
        age = int(st.get("mode_age_ms", "0"))
    except ValueError:
        return None
    if age > MODE_FRESH_MS or st["mode"] == "UNKNOWN":
        return "OFF"
    return st["mode"]


class EspModeReader:
    """Reads the transmitter's mode from the ESP32 USB port (10), if it is plugged in."""

    def __init__(self):
        self.dev = None

    def read(self) -> str | None:
        if self.dev is None:
            found = devices.esp_ports()
            if not found:
                return None
            try:
                self.dev = devices.LineDevice(found[0].device)
            except Exception:
                return None
        try:
            return mode_from_status(devices.fields(self.dev.command("STATUS", "STATUS", timeout=1)))
        except Exception:
            # The port goes away if the ESP32 is powered only by the transmitter.
            self.close()
            return None

    def close(self):
        if self.dev:
            self.dev.close()
        self.dev = None


def wait_for_mode(ui: Ui, wanted: str, title: str, how: str) -> str:
    """Ask for a power-up mode and wait for it.

    Returns "ok" when the ESP32 confirms the mode, "unverified" when the person
    pressed Continue with no ESP32 port to check, or "Skip".
    """
    reader = EspModeReader()
    shown = object()
    try:
        while True:
            mode = reader.read()
            if mode == wanted:
                return "ok"
            if mode is None:
                text = (how + "\n\nTip: plug in the ESP32 USB port (10) too, and the app checks the mode "
                        "for you. Otherwise press Continue once it is.")
                buttons = ("Continue", "Skip")
            else:
                text = (how + f"\n\nThe transmitter is {MODE_WORDS.get(mode, mode)} now. "
                        "The test goes on by itself when it is in the right mode.")
                buttons = ("Skip",)
            if (text, buttons) != shown:
                ui.show(title, text, buttons)
                shown = (text, buttons)
            choice = ui.poll()
            if choice == "Skip":
                return "Skip"
            if choice == "Continue":
                return "unverified"
            ui.sleep(0.5)
    finally:
        reader.close()


def bluetooth_fixes() -> list[str]:
    fixes = []
    if devices.mac_bluetooth_paired(devices.TX_BLE_NAME):
        fixes.append(f"This Mac has an old pairing with \u201c{devices.TX_BLE_NAME}\u201d. Remove it (System Settings > "
                     "Bluetooth > (i) > Forget This Device) and scan again.")
    fixes += [
        "Check the transmitter is in simulator mode (Ch5 (8) held at power-up, solid LED).",
        "The ESP32 runs Bluetooth: plug in its USB port (10). If no port appears, its firmware is not running; "
        "flash it with the RC Configurator, then check its 3.3 V and GND joints if it still does not appear.",
        "Check the ESP32-C3's antenna area and joints.",
        "If another computer or phone is paired with it, remove that pairing and try again.",
    ]
    return fixes


def run_bluetooth(ui: Ui):
    if not devices.ble_available():
        ui.set("bluetooth", SKIP, "Bluetooth scanning is not available on this computer")
        return
    ui.running("bluetooth")
    mode = wait_for_mode(ui, "SIMULATOR", "Bluetooth",
                         "Switch the transmitter off. Then hold Ch5 (8) by itself and switch it on "
                         "(simulator mode, solid LED). Keep any other transmitter switched off.")
    if mode == "Skip":
        ui.set("bluetooth", SKIP, "skipped")
        return
    while True:
        ui.show("Bluetooth", f"Looking for “{devices.TX_BLE_NAME}” ...", ())
        try:
            rssi = devices.ble_scan_for(devices.TX_BLE_NAME, 20)
        except Exception as exc:
            ui.set("bluetooth", SKIP, f"could not scan: {exc}", [
                "Allow Bluetooth for this app in System Settings > Privacy & Security > Bluetooth."])
            return
        if rssi is not None:
            ui.set("bluetooth", PASS, f"advertising, signal {rssi} dBm")
            return
        if devices.mac_bluetooth_connected(devices.TX_BLE_NAME):
            ui.set("bluetooth", PASS, "connected to this Mac")
            return
        again = ui.ask("Bluetooth", "The transmitter was not found over Bluetooth.", ("Scan again", "It failed"))
        if again != "Scan again":
            ui.set("bluetooth", FAIL, "not advertising in simulator mode", bluetooth_fixes())
            return


def run_radio_tx(ui: Ui, role: str = "?"):
    if role == "STUDENT":
        ui.set("radio_tx", SKIP, "a student transmitter never uses its own radio", [
            "To test the radio, set the transmitter to Master in the RC Configurator and test again."])
        return
    ui.running("radio_tx")
    mode = wait_for_mode(ui, "FLIGHT", "Radio transmit",
                         "Optional. Switch the transmitter off, then switch it on normally: nothing held, "
                         "throttle stick all the way down (solid LED).")
    if mode == "Skip":
        ui.set("radio_tx", SKIP, "skipped")
        return
    port = wait_for_port(ui, devices.rx_ports, "Radio transmit",
                         "Plug any receiver into this computer by USB.\n\nThe receiver counts the "
                         "transmitter's packets, even if they are not bound.", buttons=("Skip",))
    if isinstance(port, str) or port is None:
        ui.set("radio_tx", SKIP, "no receiver connected")
        return
    try:
        rx = devices.LineDevice(port.device)
    except Exception as exc:
        ui.set("radio_tx", SKIP, f"cannot open the receiver: {exc}")
        return
    try:
        ui.show("Radio transmit", "Counting packets ...", ("Skip",))
        first = devices.fields(rx.command("STATUS", "STATUS", timeout=2))
        if not first:
            ui.set("radio_tx", SKIP, "the receiver does not answer STATUS (update its firmware)")
            return
        if first.get("radio") != "OK":
            ui.set("radio_tx", SKIP, "the receiver's own radio failed; use another receiver")
            return
        start = int(first.get("rx", 0))
        end = time.monotonic() + 15
        last = first
        while time.monotonic() < end:
            ui.sleep(1)
            if ui.poll() == "Skip":
                ui.set("radio_tx", SKIP, "skipped")
                return
            last = devices.fields(rx.command("STATUS", "STATUS", timeout=2)) or last
            got = int(last.get("rx", 0)) - start
            if got >= 30:
                ui.set("radio_tx", PASS, f"receiver heard {got} packets, signal {last.get('rssi', '?')} dBm")
                return
        ui.set("radio_tx", FAIL, "the receiver heard nothing", [
            "Is the transmitter switched on normally (solid LED)? A fast blink is the throttle safety lock "
            "and sends nothing: lower the throttle and switch it on again.",
            "Check the RFM95 antenna and its joints; the chip itself answered earlier."])
    finally:
        rx.close()


def run_safely(ui: Ui):
    try:
        run(ui)
    except _OldFirmware:
        pass
