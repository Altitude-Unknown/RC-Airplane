"""YELLOWSTONE (HAB tracker) board test.

The board under test runs the airborne firmware, which answers INFO, STATUS,
GPS, SELFTEST and SEND on USB. A second, known-good YELLOWSTONE running the
ground firmware stays plugged in as the reference ground station: it hears
the board's telemetry (the radio transmits) and sends it a harmless PING
command (the radio receives). PING is never forwarded to SHERPA, so the test
can't fire a cutdown.

The app remembers the reference by its USB serial number, so plugging it in
doesn't start a test; plugging in any other YELLOWSTONE does.
"""
from __future__ import annotations

import time

from . import devices
from .core import FAIL, PASS, SKIP, WARN, Check, Ui

KEY = "yellowstone"
TITLE = "YELLOWSTONE"

# Bench pressure must be inside this (Pa): sea level to about 4,000 m.
PRESSURE_MIN_PA, PRESSURE_MAX_PA = 60000, 108500
# A packet the reference hears must carry the pressure the board just read.
PRESSURE_MATCH_PA = 300
# Ground telemetry rows: 24 fields (firmware before 2026-12-20) or 28 (adds
# snr_db, flight_id, tx_count, flags). The fields used here keep their places.
GROUND_CSV_FIELDS = (24, 28)

CHECKS = [
    ("usb", "Board answers on USB"),
    ("firmware", "Airborne firmware with board-test commands"),
    ("crystal", "32.768 kHz crystal"),
    ("gps", "GPS module answers (I2C)"),
    ("baro", "Pressure sensor reads"),
    ("sd", "SD card writes and reads back"),
    ("lora_chip", "LoRa radio chip (RFM95)"),
    ("lora_tx", "Radio transmits (reference hears it)"),
    ("lora_rx", "Radio receives (hears the reference)"),
    ("gps_fix", "GPS 3D fix"),
]


def make_checks() -> list[Check]:
    return [Check(cid, name) for cid, name in CHECKS]


# ---------------------------------------------------------------------------
# Pure helpers (tested without hardware)
# ---------------------------------------------------------------------------

def _int(value, default=0):
    try:
        return int(str(value), 0)
    except (TypeError, ValueError):
        return default


def evaluate_selftest(st: dict) -> dict:
    """SELFTEST fields -> {check id: (status, detail, fixes)}."""
    out = {}
    if st.get("gps") == "OK":
        out["gps"] = (PASS, f"u-blox answered ({_int(st.get('sats'))} satellites seen)", [])
    else:
        out["gps"] = (FAIL, "no GPS on I2C", [
            "Check the u-blox GPS joints, its 3.3 V and backup supply, and SDA/SCL to the SAMD21 "
            "(it answers at I2C 0x42)."])

    pa, tc = _int(st.get("pa")), _int(st.get("tc")) / 100
    baro = st.get("baro")
    if baro == "NONE":
        out["baro"] = (FAIL, "no pressure sensor at I2C 0x76 or 0x77", [
            "Check the MS5611 joints (especially the pads under the metal can), its 3.3 V, and SDA/SCL."])
    elif baro != "OK":
        out["baro"] = (FAIL, f"found at {st.get('addr', '?')} but gave no reading", [
            "Reflow the pressure sensor; a sensor that answers but never converts is usually a bad joint."])
    elif not PRESSURE_MIN_PA <= pa <= PRESSURE_MAX_PA:
        out["baro"] = (FAIL, f"{pa / 100:.1f} hPa is not a real bench pressure", [
            "Reflow the pressure sensor; if it stays wrong, replace it."])
    elif not -20 <= tc <= 60:
        out["baro"] = (WARN, f"{pa / 100:.1f} hPa but {tc:.1f} °C", [
            "The temperature reading looks wrong; check the sensor."])
    else:
        out["baro"] = (PASS, f"{pa / 100:.1f} hPa, {tc:.1f} °C", [])

    sd = st.get("sd")
    if sd == "OK":
        out["sd"] = (PASS, "wrote a test file and read it back", [])
    elif sd == "NOCARD":
        out["sd"] = (FAIL, "no card found", [
            "Insert a FAT32 microSD card and test again. If a card is in, check the SD socket joints "
            "and its chip select (D10)."])
    else:
        out["sd"] = (FAIL, f"card found but the {('write' if sd == 'WRITE' else 'read-back')} failed", [
            "Try another card (FAT32). If it still fails, check the SD socket's data joints."])

    if st.get("lora") == "OK":
        out["lora_chip"] = (PASS, "RFM95 answered", [])
    else:
        out["lora_chip"] = (FAIL, "RFM95 did not answer", [
            "Check the RFM95 joints, its 3.3 V, and CS (D8), RESET (D9) and DIO0 (D3) to the SAMD21."])
    return out


def crystal_result(clock: str):
    if clock == "crystal":
        return PASS, "the firmware started on the crystal", []
    if clock == "crystalless":
        return WARN, "crystalless firmware: the crystal was not tested", [
            "Flash the normal (crystal) airborne build to test the crystal."]
    return WARN, "firmware did not say", []


def parse_ground_row(line: str | None):
    """A ground telemetry CSV row -> {'pressure_pa', 'rssi', 'packet'}, or None.

    A board paired with a different flight than the reference (or unpaired)
    shows up on the reference as
    STATUS,FOREIGN_PACKET,<flight>,rssi,<r>,pa,<pressure>,tx,<count>, which
    still proves the radio transmits.
    """
    if line and line.startswith("STATUS,FOREIGN_PACKET,"):
        parts = line.split(",")
        try:
            return {"pressure_pa": int(parts[6]), "rssi": int(parts[4]), "packet": int(parts[8])}
        except (IndexError, ValueError):
            return None
    if not line or line.startswith(("lat,", "STATUS", "INFO")):
        return None
    parts = line.split(",")
    if len(parts) not in GROUND_CSV_FIELDS:
        return None
    try:
        return {"pressure_pa": int(parts[9]), "rssi": int(parts[16]), "packet": int(parts[17])}
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# Talking to the boards
# ---------------------------------------------------------------------------

def probe(port) -> tuple[str, dict]:
    """What a YELLOWSTONE port is running.

    Returns (kind, info): 'airborne' (with test commands), 'ground',
    'old-ground' (no INFO, no PING), 'old-airborne' (no test commands),
    'bootloader' or 'silent'.
    """
    dev = None
    try:
        dev = devices.LineDevice(port.device)
        # Airborne is busy for ~3 s while it transmits (SF12), so allow time.
        reply = dev.command("INFO", ("INFO", "STATUS,UNKNOWN_COMMAND"), timeout=6.0)
        if reply and reply.startswith("INFO"):
            info = devices.fields(reply)
            return ("airborne" if info.get("role") == "airborne" else "ground"), info
        if reply:
            return "old-ground", {}
        end = time.monotonic() + 9  # old airborne firmware prints a line per packet (8 s)
        while time.monotonic() < end:
            line = dev.read_line(max(0.05, end - time.monotonic()))
            if line and line.startswith(("Sent:", "LoRa ready", "GPS ")):
                return "old-airborne", {}
    except Exception:
        return "silent", {}
    finally:
        if dev:
            dev.close()
    if devices.samba_version(port.device):
        return "bootloader", {}
    return "silent", {}


class Bench:
    """The board under test and the reference ground station."""

    def __init__(self, ui: Ui):
        self.ui = ui
        self.uut = self.ref = None
        self.uut_port = self.ref_port = None
        self.ref_kind = ""
        self.ref_info: dict = {}
        self.uut_info: dict = {}

    def close(self):
        for dev in (self.uut, self.ref):
            if dev:
                dev.close()
        self.uut = self.ref = None

    def cmd(self, line, prefixes, timeout=6.0) -> dict:
        try:
            return devices.fields(self.uut.command(line, prefixes, timeout=timeout)) if self.uut else {}
        except Exception:
            return {}


def find_boards(ui: Ui, bench: Bench):
    """Wait for the board under test; sort out the reference. Returns the UUT's kind."""
    reference = devices.yellowstone_reference_serial()
    start = time.monotonic()
    while True:
        found = devices.yellowstone_ports()
        others = [p for p in found if not reference or (p.serial_number or "") != reference]
        ref = next((p for p in found if reference and (p.serial_number or "") == reference), None)
        kinds = {p.device: probe(p) for p in others}

        if not reference:
            grounds = [p for p in others if kinds[p.device][0] in ("ground", "old-ground")]
            if len(grounds) == 1:
                ref = grounds[0]
                reference = ref.serial_number or ""
                devices.save_yellowstone_reference(reference)
                ui.log(f"Reference ground station saved: {devices.short_serial(ref)}")
                others = [p for p in others if p is not ref]
        if ref is not None and (bench.ref_port is None or bench.ref_port.device != ref.device):
            bench.ref_port = ref
            bench.ref_kind, bench.ref_info = kinds[ref.device] if ref.device in kinds else probe(ref)
        elif ref is None:
            bench.ref_port, bench.ref_kind, bench.ref_info = None, "", {}

        if others:
            port = others[0]
            bench.uut_port = port
            return kinds[port.device][0]

        elapsed = time.monotonic() - start
        text = "Plug the YELLOWSTONE to test into this computer. It must run the airborne firmware.\n\n"
        if ref is None:
            text += ("For the radio checks, also plug in your reference YELLOWSTONE running the ground "
                     "firmware (close the Ground Station app first). The app remembers it.")
        else:
            text += f"Reference ground station {devices.short_serial(ref)} is connected."
        if elapsed > 20:
            text += ("\n\nNothing showing up? If double-tapping reset brings up the YSTONEBOOT drive but the "
                     "board vanishes from USB when it starts its firmware, the 32.768 kHz crystal is not "
                     "starting (check XTAL1 and its load capacitors C2/C3).")
        ui.show("Connect the YELLOWSTONE", text, ("Crystal fault",) if elapsed > 20 else ())
        if ui.poll() == "Crystal fault":
            return "crystal-fault"
        ui.sleep(1.5)


def run(ui: Ui):
    bench = Bench(ui)
    try:
        _run(ui, bench)
    finally:
        bench.close()


def _run(ui: Ui, bench: Bench):
    ui.running("usb")
    kind = find_boards(ui, bench)
    if kind == "crystal-fault":
        ui.set("usb", FAIL, "the firmware never starts on USB")
        ui.set("crystal", FAIL, "only the bootloader runs", [
            "The firmware waits for the 32.768 kHz crystal. Replace C2/C3 with 6.8 pF C0G and reflow or "
            "replace XTAL1. A crystalless build will run meanwhile."])
        ui.skip_pending("the firmware does not start")
        return

    port = bench.uut_port
    ui.identify(devices.short_serial(port), f"USB serial {port.serial_number or '?'}")

    if kind == "bootloader":
        ui.show("Start the firmware", "This board is in its bootloader (YSTONEBOOT). Press reset once.")
        end = time.monotonic() + 15
        kind = "bootloader"
        while time.monotonic() < end:
            ui.sleep(1.5)
            same = [p for p in devices.yellowstone_ports() if p.serial_number == port.serial_number]
            if same:
                kind = probe(same[0])[0]
                if kind != "bootloader":
                    bench.uut_port = port = same[0]
                    break
        if kind in ("bootloader", "silent"):
            ui.set("usb", FAIL, "the firmware does not start after reset")
            ui.set("crystal", FAIL, "in the bootloader, the firmware never comes up", [
                "If the board disappears from USB after reset, the firmware is waiting for the 32.768 kHz "
                "crystal: replace C2/C3 with 6.8 pF C0G and reflow or replace XTAL1.",
                "If there is no firmware on it yet, flash the airborne firmware."])
            ui.skip_pending("the firmware does not start")
            return

    if kind == "silent":
        ui.set("usb", FAIL, "on USB but does not answer", [
            "Flash the airborne firmware, then test again. Close any serial monitor or the Ground Station app."])
        ui.skip_pending("the board did not answer")
        return
    ui.set("usb", PASS, f"answered on {port.device}")

    if kind in ("ground", "old-ground"):
        ui.set("firmware", FAIL, "runs the ground firmware", [
            "Flash the airborne firmware for the test (the board can go back to ground afterward)."])
        ui.skip_pending("needs the airborne firmware")
        return
    if kind == "old-airborne":
        ui.set("firmware", FAIL, "airborne firmware without the board-test commands", [
            "Flash the current airborne firmware (YELLOWSTONE repo, 2026-12-15 or newer)."])
        ui.skip_pending("needs newer airborne firmware")
        return

    bench.uut = devices.LineDevice(port.device)
    info = bench.cmd("INFO", "INFO")
    bench.uut_info = info
    ui.set("firmware", PASS, info.get("fw", "airborne"))
    ui.set("crystal", *crystal_result(info.get("clock", "")))

    for cid in ("gps", "baro", "sd", "lora_chip"):
        ui.running(cid)
    st = run_selftest(ui, bench)
    if not st:
        ui.set("gps", FAIL, "SELFTEST got no reply")
        ui.skip_pending("the self-test did not reply")
        return

    run_radio(ui, bench, st)
    run_gps_fix(ui, bench)


def run_selftest(ui: Ui, bench: Bench) -> dict:
    while True:
        st = bench.cmd("SELFTEST", "SELFTEST", timeout=15)
        if not st:
            return {}
        results = evaluate_selftest(st)
        if results["sd"][0] == FAIL and st.get("sd") == "NOCARD":
            answer = ui.ask("SD card", "No SD card found. Insert a FAT32 microSD card and press Retry.",
                            ("Retry", "Skip"))
            if answer == "Retry":
                continue
        for cid, (status, detail, fixes) in results.items():
            ui.set(cid, status, detail, fixes)
        return st


def run_radio(ui: Ui, bench: Bench, st: dict):
    ui.running("lora_tx")
    ui.running("lora_rx")
    if ui.checks["lora_chip"].status != PASS:
        ui.set("lora_tx", SKIP, "the radio chip failed")
        ui.set("lora_rx", SKIP, "the radio chip failed")
        return
    if bench.ref_port is None:
        fix = ["Plug in a known-good YELLOWSTONE running the ground firmware as the reference, then test again."]
        ui.set("lora_tx", SKIP, "no reference ground station", fix)
        ui.set("lora_rx", SKIP, "no reference ground station", fix)
        return
    try:
        bench.ref = devices.LineDevice(bench.ref_port.device)
    except Exception as exc:
        fix = ["Close the Ground Station app or any serial monitor using the reference board."]
        ui.set("lora_tx", SKIP, f"reference port busy ({exc})", fix)
        ui.set("lora_rx", SKIP, "reference port busy", fix)
        return

    # Firmware from 2026-12-20 (INFO shows flight=) uses the 500 kHz Part 15
    # radio setting; older firmware uses 125 kHz. The two can't hear each other.
    uut_new = "flight" in bench.uut_info
    ref_new = "flight" in bench.ref_info
    if uut_new != ref_new:
        older = "reference" if uut_new else "board under test"
        fix = [f"Flash the {older} with YELLOWSTONE firmware from 2026-12-20 or newer: "
               "both boards must use the same radio settings."]
        ui.set("lora_tx", SKIP, f"the {older} runs firmware with the old radio settings", fix)
        ui.set("lora_rx", SKIP, f"the {older} runs firmware with the old radio settings", fix)
        return

    running = bench.cmd("STATUS", "STATUS").get("running") == "1"
    if not running:
        if uut_new:
            ui.set("lora_tx", SKIP, "the board's radio isn't running", [
                "Check the RFM95 joints: the firmware retries the radio every 10 s."])
        else:
            ui.set("lora_tx", SKIP, "the board doesn't transmit without its GPS", [
                "Fix the GPS first; this airborne firmware only sends telemetry with a GPS."])
    else:
        run_transmit(ui, bench, _int(st.get("pa")) if st.get("baro") == "OK" else None)

    if bench.ref_kind != "ground":
        ui.set("lora_rx", SKIP, "the reference runs older ground firmware (no PING)", [
            "Flash the current ground firmware (2026-12-15 or newer) on the reference."])
    else:
        run_receive(ui, bench)


def run_transmit(ui: Ui, bench: Bench, pressure_pa: int | None):
    ui.show("Radio check", "The board is sending telemetry; the reference ground station is listening. "
                           "This takes up to half a minute.")
    mismatched = None
    for _attempt in range(3):
        bench.ref.flush_input()
        bench.cmd("SEND", "SEND")
        end = time.monotonic() + 9
        while time.monotonic() < end:
            ui.check_stop()
            row = parse_ground_row(bench.ref.read_line(max(0.05, end - time.monotonic())))
            if not row:
                continue
            if pressure_pa is None or abs(row["pressure_pa"] - pressure_pa) <= PRESSURE_MATCH_PA:
                ui.set("lora_tx", PASS, f"reference heard it at {row['rssi']} dBm")
                return
            mismatched = row
    if mismatched:
        ui.set("lora_tx", WARN, "the reference heard a packet, but not with this board's pressure", [
            "Another airborne YELLOWSTONE may be on nearby. Switch it off and test again."])
    else:
        ui.set("lora_tx", FAIL, "the reference heard nothing in 3 tries", [
            "Check the antenna and the RFM95's antenna pin joint.",
            "Make sure the reference works: it should show packets from a known-good airborne board."])


def run_receive(ui: Ui, bench: Bench):
    ui.show("Radio check", "The reference ground station is sending a test PING (never a cutdown).")
    before = _int(bench.cmd("STATUS", "STATUS").get("pings"))
    for _attempt in range(3):
        try:
            bench.ref.command("CMD,PING", "STATUS,PING_SENT", timeout=20)
        except Exception:
            pass
        st = bench.cmd("STATUS", "STATUS")
        if _int(st.get("pings")) > before:
            ui.set("lora_rx", PASS, f"heard {_int(st.get('pings')) - before} pings at {st.get('pingrssi', '?')} dBm")
            return
    ui.set("lora_rx", FAIL, "heard none of the reference's pings", [
        "Check the RFM95's DIO0 (D3) joint: the radio receives through that interrupt.",
        "Check the antenna and the RFM95's antenna pin joint."])


def run_gps_fix(ui: Ui, bench: Bench):
    ui.running("gps_fix")
    if ui.checks["gps"].status != PASS:
        ui.set("gps_fix", SKIP, "the GPS was not found")
        return
    ui.show("GPS fix", "Put the board where the GPS can see the sky (outside, or against a window), antenna up. "
                       "A first fix can take a few minutes.", ("Skip",))
    start = time.monotonic()
    sats = 0
    while True:
        g = bench.cmd("GPS", "GPS")
        fix, sats = _int(g.get("fix")), _int(g.get("sats"))
        ui.live("text", f"fix type {fix}, {sats} satellites, {int(time.monotonic() - start)} s")
        if fix >= 3:
            ui.live("clear", None)
            ui.set("gps_fix", PASS, f"3D fix with {sats} satellites in {int(time.monotonic() - start)} s")
            return
        if ui.poll() == "Skip":
            ui.live("clear", None)
            ui.set("gps_fix", SKIP if sats == 0 else WARN, f"no 3D fix ({sats} satellites seen)",
                   [] if sats == 0 else ["Satellites are seen, so the GPS works; try again with a clear sky."])
            return
        ui.sleep(2)


run_safely = run
