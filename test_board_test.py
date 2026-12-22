"""Tests for the ASCEND Board Test app (board_test/), using simulated boards."""
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from board_test import core, devices, fc_board, rx_board, tx_board, yellowstone_board
from board_test.channels import ChannelTracker
from board_test.core import FAIL, PASS, SKIP, WARN, Check, Ui


class FakeSerial:
    """Answers one command per written line, like the firmware's USB serial."""

    def __init__(self, respond):
        self.respond = respond
        self.out = []
        self.closed = False

    def write(self, data):
        for line in data.decode().splitlines():
            reply = self.respond(line.strip())
            if reply:
                self.out.extend(r + "\n" for r in ([reply] if isinstance(reply, str) else reply))

    def readline(self):
        if self.out:
            return self.out.pop(0).encode()
        time.sleep(0.005)
        return b""

    def reset_input_buffer(self):
        self.out.clear()

    def close(self):
        self.closed = True


class FakeTxM0:
    """The Tx V3 M0 in Config Mode with the board-test commands."""

    def __init__(self, board_test=True, radio="OK", oled="OK", storage="fram", role="MASTER", selftest=True):
        self.board_test, self.radio, self.oled, self.storage, self.role = board_test, radio, oled, storage, role
        self.selftest = selftest
        self.t = 0
        self.beeps = 0
        # A scripted session: sweep every stick, then press each button but Ch6.
        self.frames = []
        for i in range(60):
            v = int(1023 * i / 59)
            self.frames.append({"thr": v, "ail": 1023 - v, "ele": v, "rud": v, "btn": 0})
        self.frames.append({"thr": 1023, "ail": 512, "ele": 512, "rud": 512, "btn": 0})
        self.button_frames = [0]
        for bit in range(9):
            if bit == 7:
                continue
            self.button_frames += [1 << bit, 0]

    def respond(self, line):
        if line == "PING":
            return "PONG"
        if line == "INFO":
            info = {"mcu": "SAMD21G18", "storage": self.storage, "proto": "1.1", "role": "TX",
                    "radio_role": self.role}
            if self.board_test:
                info["board_test"] = 1
            return json.dumps(info)
        if line == "SELFTEST" and self.board_test:
            if not self.selftest:
                return None
            return f"SELFTEST radio={self.radio} oled={self.oled} storage={self.storage} esp_role={self.role}"
        if line.startswith("BEEP"):
            self.beeps += 1
            return "OK BEEP"
        if line == "IO" and self.board_test:
            if self.t < len(self.frames):
                f = self.frames[self.t]
            else:
                k = self.t - len(self.frames)
                btn = self.button_frames[min(k, len(self.button_frames) - 1)]
                f = {"thr": 1023, "ail": 512, "ele": 512, "rud": 512, "btn": btn}
            self.t += 1
            return "IO " + " ".join(f"{k}={v}" for k, v in f.items())
        return "ERR"


def answer_prompts(ui: Ui, answers: dict, stop_after: float = 20):
    """Answer each prompt by title, from a background thread."""
    def run():
        end = time.monotonic() + stop_after
        while time.monotonic() < end and not ui.stopped:
            try:
                event = ui.events.get(timeout=0.05)
            except Exception:
                continue
            if event[0] == "prompt":
                title, buttons = event[1], event[3]
                answer = answers.get(title)
                if callable(answer):
                    answer = answer()
                if answer is not None and (answer in buttons or isinstance(answer, dict)):
                    time.sleep(0.02)
                    ui.press(answer)
    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t


class TxEvaluationTests(unittest.TestCase):
    def test_full_range_passes(self):
        self.assertEqual(tx_board.evaluate_stick("ail", 3, 1020, "A1")[0], PASS)

    def test_short_range_warns_with_endpoints(self):
        status, detail, _ = tx_board.evaluate_stick("ail", 150, 900, "A1")
        self.assertEqual(status, WARN)
        self.assertIn("150-900", detail)

    def test_throttle_that_cannot_reach_low_fails(self):
        status, _, fixes = tx_board.evaluate_stick("thr", 0, 900, "A3")
        self.assertEqual(status, FAIL)
        self.assertIn("locks at power-up", fixes[0])

    def test_stuck_at_rail_points_to_open_pot(self):
        status, detail, fixes = tx_board.evaluate_stick("rud", 1020, 1023, "A0")
        self.assertEqual(status, FAIL)
        self.assertIn("did not move", detail)
        self.assertIn("A0", fixes[0])

    def test_throttle_pulse_mapping_matches_inverted_calibration(self):
        self.assertEqual(tx_board.throttle_us_at(1023), 1000)
        self.assertEqual(tx_board.throttle_us_at(0), 2000)

    def test_button_held_at_start_is_stuck_until_released(self):
        b = tx_board.ButtonTracker()
        b.feed(1 << 2)
        b.feed(1 << 2)
        self.assertEqual(b.result(2)[0], FAIL)
        self.assertIn("pressed all the time", b.result(2)[1])
        b.feed(0)
        b.feed(1 << 2)
        b.feed(0)
        self.assertEqual(b.result(2)[0], PASS)

    def test_parse_io(self):
        self.assertEqual(tx_board.parse_io("IO thr=1 ail=2 ele=3 rud=4 btn=5"),
                         {"thr": 1, "ail": 2, "ele": 3, "rud": 4, "btn": 5})
        self.assertIsNone(tx_board.parse_io("ERR"))


class ChannelTests(unittest.TestCase):
    def test_stick_and_switch_thresholds(self):
        t = ChannelTracker([("a", "A", "stick"), ("s", "S", "switch")])
        t.feed({"a": 1500, "s": 1000})
        t.feed({"a": 1950, "s": 1000})
        self.assertFalse(t.ok("a"))
        t.feed({"a": 1100, "s": 2000})
        self.assertTrue(t.all_ok())
        self.assertEqual(t.result("a", "x")[0], PASS)

    def test_unmoved_channel_reports_value(self):
        t = ChannelTracker([("a", "A", "stick")])
        t.feed({"a": 1500})
        status, detail, _ = t.result("a", "check it")
        self.assertEqual(status, FAIL)
        self.assertIn("1500", detail)


class RxParsingTests(unittest.TestCase):
    def test_v9_status(self):
        st = devices.fields("STATUS radio=OK rx=5 firmware=rx-v9-pwm-sbus sbus=PB22 sbusFrames=3 "
                            "out=1000,1500,1500,1500,1000,2000")
        self.assertEqual(rx_board.firmware_version(st), 9)
        self.assertEqual(rx_board.parse_outputs(st)["ch6"], 2000)

    def test_v8_status_has_no_outputs(self):
        st = devices.fields("STATUS radio=OK firmware=rx-v8-pwm-sbus sbus=PB22 sbusFrames=3")
        self.assertEqual(rx_board.firmware_version(st), 8)
        self.assertIsNone(rx_board.parse_outputs(st))


class DetectTests(unittest.TestCase):
    def port(self, vid, pid, product=""):
        return SimpleNamespace(vid=vid, pid=pid, product=product, description="", manufacturer="",
                               device="/dev/x", serial_number="ABC123DEF4567890")

    def test_fc_wins_over_its_receiver(self):
        ports = [self.port(0x1209, 0xA5C1), self.port(0x1209, 0x5740)]
        self.assertEqual(devices.detect_board(ports), "fc")

    def test_tx_and_rx(self):
        self.assertEqual(devices.detect_board([self.port(0x1209, 0xA5C0)]), "tx")
        self.assertEqual(devices.detect_board([self.port(0x239A, 0x800B)]), "rx")
        self.assertIsNone(devices.detect_board([self.port(0x303A, 0x1001)]))

    def test_short_serial(self):
        self.assertEqual(devices.short_serial(self.port(0, 0)), "F4567890")


class LogTests(unittest.TestCase):
    def test_log_and_history_keep_latest_per_board(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            a = [Check("x", "X", PASS), Check("y", "Y", FAIL, "broken")]
            core.log_run("tx", "AAA", a, directory=d)
            core.log_run("tx", "AAA", [Check("x", "X", PASS), Check("y", "Y", PASS)], directory=d)
            core.log_run("tx", "BBB", a, directory=d)
            rows = core.read_history("tx", directory=d)
            self.assertEqual([r["board"] for r in rows], ["AAA", "BBB"])
            self.assertEqual(rows[0]["result"], PASS)
            self.assertEqual(rows[0]["runs"], 2)
            self.assertIn("Y: broken", rows[1]["problems"])

    def test_overall(self):
        self.assertEqual(core.overall([Check("a", "A", PASS)]), PASS)
        self.assertEqual(core.overall([Check("a", "A", PASS), Check("b", "B", SKIP)]), "INCOMPLETE")
        self.assertEqual(core.overall([Check("a", "A", WARN)]), WARN)
        self.assertEqual(core.overall([Check("a", "A", FAIL), Check("b", "B", SKIP)]), FAIL)

    def test_report_lists_fixes(self):
        text = core.report_text("T", "AAA", [Check("y", "Y", FAIL, "broken", ["solder it"])])
        self.assertIn("Y: solder it", text)


class TxRunTests(unittest.TestCase):
    def run_tx(self, m0, answers):
        checks = tx_board.make_checks()
        ui = Ui(checks)
        port = SimpleNamespace(device="/dev/fake-tx", serial_number="0123456789ABCDEF")
        fake = FakeSerial(m0.respond)
        with mock.patch.object(devices, "tx_ports", return_value=[port]), \
                mock.patch.object(devices, "rx_ports", return_value=[]), \
                mock.patch.object(devices, "esp_ports", return_value=[]), \
                mock.patch.object(devices, "ble_available", return_value=False), \
                mock.patch.object(devices.LineDevice, "__init__",
                                  lambda self, dev, baud=115200, serial_factory=None: setattr(self, "ser", fake)):
            answer_prompts(ui, answers)
            done = threading.Event()

            def work():
                try:
                    tx_board.run_safely(ui)
                finally:
                    ui.skip_pending("not reached")
                    ui.stop()
                    done.set()
            threading.Thread(target=work, daemon=True).start()
            self.assertTrue(done.wait(30), "the Tx test did not finish")
        return ui

    def test_full_run_with_a_dead_ch6_button(self):
        m0 = FakeTxM0()
        ui = self.run_tx(m0, {"Display": "Yes", "Speaker": "Yes", "Radio transmit": "Skip",
                              "Buttons": lambda: time.sleep(3) or "Done"})
        r = {c.id: c for c in ui.results()}
        self.assertEqual(ui.board_id, "89ABCDEF")
        for cid in ("usb", "firmware", "esp_link", "storage", "radio_chip", "display", "speaker",
                    "stick_thr", "stick_ail", "stick_ele", "stick_rud"):
            self.assertEqual(r[cid].status, PASS, (cid, r[cid].detail))
        for bit in (0, 1, 2, 3, 4, 5, 6, 8):
            self.assertEqual(r[f"button_{bit}"].status, PASS, bit)
        self.assertEqual(r["button_7"].status, FAIL)
        self.assertIn("D7", r["button_7"].fixes[0])
        self.assertEqual(r["bluetooth"].status, SKIP)
        self.assertGreaterEqual(m0.beeps, 1)

    def test_old_firmware_asks_for_an_update(self):
        ui = self.run_tx(FakeTxM0(board_test=False), {"Speaker": "Yes"})
        r = {c.id: c for c in ui.results()}
        self.assertEqual(r["firmware"].status, FAIL)
        self.assertIn("RC Configurator", r["firmware"].fixes[0])
        self.assertEqual(r["storage"].status, PASS)
        self.assertEqual(r["esp_link"].status, PASS)
        self.assertEqual(r["speaker"].status, PASS)
        self.assertEqual(r["stick_thr"].status, SKIP)

    def test_radio_and_display_faults(self):
        ui = self.run_tx(FakeTxM0(radio="FAIL", oled="FAIL", storage="internal_flash", role="UNCONFIGURED"),
                         {"Speaker": "No", "Radio transmit": "Skip", "Buttons": lambda: time.sleep(3) or "Done"})
        r = {c.id: c for c in ui.results()}
        self.assertEqual(r["radio_chip"].status, FAIL)
        self.assertIn("CS D8", r["radio_chip"].fixes[0])
        self.assertEqual(r["display"].status, FAIL)
        self.assertEqual(r["storage"].status, FAIL)
        self.assertEqual(r["esp_link"].status, WARN)
        self.assertEqual(r["speaker"].status, FAIL)


    def test_buddy_link_fault(self):
        ui = self.run_tx(FakeTxM0(role="NONE"),
                         {"Display": "Yes", "Speaker": "Yes", "Radio transmit": "Skip",
                          "Buttons": lambda: time.sleep(3) or "Done"})
        r = {c.id: c for c in ui.results()}
        self.assertEqual(r["esp_link"].status, FAIL)
        self.assertIn("buddy link fault", r["esp_link"].detail)
        self.assertIn("PB22", r["esp_link"].fixes[1])

    def test_selftest_without_reply_uses_info(self):
        with mock.patch.object(tx_board, "SELFTEST_TIMEOUT", 0.3):
            ui = self.run_tx(FakeTxM0(selftest=False, role="UNCONFIGURED"),
                             {"Speaker": "Yes", "Radio transmit": "Skip",
                              "Buttons": lambda: time.sleep(3) or "Done"})
        r = {c.id: c for c in ui.results()}
        self.assertEqual(r["radio_chip"].status, FAIL)
        self.assertIn("M0 still answers", r["radio_chip"].detail)
        self.assertIn("display header", r["radio_chip"].fixes[0])
        self.assertEqual(r["storage"].status, PASS)
        self.assertEqual(r["esp_link"].status, WARN)
        self.assertEqual(r["display"].status, SKIP)


class TxModeTests(unittest.TestCase):
    """The radio and Bluetooth checks wait for the right power-up mode."""

    def test_radio_check_comes_before_bluetooth(self):
        ids = [c.id for c in tx_board.make_checks()]
        self.assertLess(ids.index("radio_tx"), ids.index("bluetooth"))

    def test_mode_from_status(self):
        st = devices.fields("STATUS student_link=disconnected role=MASTER mode=FLIGHT mode_age_ms=108 mac=9A")
        self.assertEqual(tx_board.mode_from_status(st), "FLIGHT")
        self.assertEqual(tx_board.mode_from_status({"mode": "SIMULATOR", "mode_age_ms": "400"}), "SIMULATOR")
        self.assertEqual(tx_board.mode_from_status({"mode": "FLIGHT", "mode_age_ms": "4294967295"}), "OFF")
        self.assertEqual(tx_board.mode_from_status({"mode": "UNKNOWN", "mode_age_ms": "10"}), "OFF")
        self.assertIsNone(tx_board.mode_from_status({}))

    def run_radio(self, modes, answer, role="MASTER"):
        """run_radio_tx with the ESP32 reporting each mode in turn (None = no ESP32 port).

        answer(text, buttons) returns the button to press, or None."""
        ui = Ui(tx_board.make_checks())
        seq = list(modes)
        prompts = []

        def read(_self):
            return seq.pop(0) if len(seq) > 1 else seq[0]
        with mock.patch.object(tx_board.EspModeReader, "read", read), \
                mock.patch.object(devices, "rx_ports", return_value=[]):
            def record():
                while not ui.stopped:
                    try:
                        event = ui.events.get(timeout=0.05)
                    except Exception:
                        continue
                    if event[0] == "prompt":
                        prompts.append((event[1], event[2], tuple(event[3])))
                        choice = answer(event[2], tuple(event[3]))
                        if choice:
                            ui.press(choice)
            threading.Thread(target=record, daemon=True).start()
            done = threading.Event()

            def work():
                try:
                    tx_board.run_radio_tx(ui, role)
                finally:
                    ui.stop()
                    done.set()
            threading.Thread(target=work, daemon=True).start()
            self.assertTrue(done.wait(15))
        return {c.id: c for c in ui.results()}["radio_tx"], prompts

    def test_radio_waits_until_the_tx_leaves_simulator_mode(self):
        result, prompts = self.run_radio(["SIMULATOR", "SIMULATOR", "OFF", "FLIGHT"],
                                         lambda text, _: "Skip" if "Plug any receiver" in text else None)
        texts = [t for title, t, _ in prompts if title == "Radio transmit"]
        self.assertIn("in simulator mode now", texts[0])
        self.assertTrue(any("is off" in t for t in texts))
        # Only after FLIGHT does it ask for a receiver.
        self.assertIn("Plug any receiver", texts[-1])
        self.assertTrue(all("Plug any receiver" not in t for t in texts[:-1]))
        self.assertEqual(result.detail, "no receiver connected")

    def test_without_the_esp32_the_person_confirms(self):
        result, prompts = self.run_radio([None], lambda text, buttons: "Continue" if "Continue" in buttons
                                         else "Skip")
        self.assertIn("ESP32 USB port (10)", prompts[0][1])
        self.assertIn("Plug any receiver", prompts[-1][1])
        self.assertEqual(result.detail, "no receiver connected")

    def test_student_transmitter_skips_the_radio(self):
        result, prompts = self.run_radio(["FLIGHT"], lambda *_: None, role="STUDENT")
        self.assertEqual(result.status, SKIP)
        self.assertIn("student", result.detail)
        self.assertEqual(prompts, [])


class ConfigModeWaitTests(unittest.TestCase):
    """Switching the transmitter on in the wrong mode is not a fault."""

    def wait(self, modes, opens, answer):
        ui = Ui(tx_board.make_checks())
        port = SimpleNamespace(device="/dev/fake-tx", serial_number="0123456789ABCDEF")
        seq, opened = list(modes), list(opens)
        prompts, result = [], {}

        def read(_self):
            return seq.pop(0) if len(seq) > 1 else seq[0]

        def open_config(_ui, _port, timeout=6):
            return opened.pop(0) if len(opened) > 1 else opened[0]
        with mock.patch.object(tx_board.EspModeReader, "read", read), \
                mock.patch.object(tx_board, "open_config", open_config), \
                mock.patch.object(devices, "tx_ports", return_value=[port]), \
                mock.patch.object(devices, "samba_version", return_value=None):
            def record():
                while not ui.stopped:
                    try:
                        event = ui.events.get(timeout=0.05)
                    except Exception:
                        continue
                    if event[0] == "prompt":
                        prompts.append(event[2])
                        choice = answer(event[1], event[2])
                        if choice:
                            ui.press(choice)
            threading.Thread(target=record, daemon=True).start()
            done = threading.Event()

            def work():
                try:
                    result["dev"] = tx_board.wait_for_config_mode(ui, port)[0]
                finally:
                    ui.stop()
                    done.set()
            threading.Thread(target=work, daemon=True).start()
            self.assertTrue(done.wait(15))
        return result.get("dev"), {c.id: c for c in ui.results()}, prompts

    def test_waits_through_power_cycles_until_config_mode(self):
        dev, r, prompts = self.wait(["SIMULATOR", "SIMULATOR", "OFF", "FLIGHT", "CONFIG"],
                                    [None, None, None, None, "DEV"], lambda *_: None)
        self.assertEqual(dev, "DEV")
        self.assertIn("in simulator mode, not in Config Mode", prompts[0])
        self.assertTrue(any("is off" in t for t in prompts))
        self.assertNotEqual(r["usb"].status, FAIL)

    def test_stopping_while_waiting_is_not_a_failure(self):
        dev, r, _ = self.wait(["FLIGHT"], [None],
                              lambda title, _: "Stop test" if title == "Waiting for Config Mode" else None)
        self.assertIsNone(dev)
        self.assertEqual(r["usb"].status, SKIP)
        self.assertNotIn(FAIL, {c.status for c in r.values()})

    def test_silent_in_config_mode_is_a_failure(self):
        def answer(title, _):
            return {"Waiting for Config Mode": "It is in Config Mode", "The M0 does not answer": "Stop test"}.get(title)
        dev, r, _ = self.wait([None], [None], answer)
        self.assertIsNone(dev)
        self.assertEqual(r["usb"].status, FAIL)
        self.assertIn("ESP32", r["usb"].fixes[1])


class FakeFcLink:
    """Just enough of fc_board.Link for the LED checks."""

    def __init__(self, lamp=True, fix_type=1):
        import fc_board_test as fbt
        self.tel = fbt.Telemetry()
        self.tel.last["GPS_RAW_INT"] = SimpleNamespace(fix_type=fix_type)
        self.lamp, self.sent, self.pending = lamp, [], None
        link = self

        class Mav:
            def command_long_send(self, _sys, _comp, command, _conf, p1, *rest):
                link.sent.append((command, p1))
                link.pending = command
        self.m = SimpleNamespace(target_system=1, target_component=1, mav=Mav())

    def pump(self, seconds):
        if self.pending is not None:
            self.tel.last["COMMAND_ACK"] = SimpleNamespace(command=self.pending, result=0 if self.lamp else 3)
            self.pending = None


class FcLedTests(unittest.TestCase):
    def leds(self, lamp_marked, status_marked, lamp=True, fix_type=1, imu=PASS):
        ui = Ui(fc_board.make_checks())
        for cid in ("imu", "baro", "compass"):
            ui.set(cid, PASS)
        ui.set("imu", imu)
        link = FakeFcLink(lamp=lamp, fix_type=fix_type)
        answer_prompts(ui, {"LED lamp test": {"button": "Done", "marked": lamp_marked},
                            "Health LEDs": {"button": "Done", "marked": status_marked}})
        fc_board.run_leds(ui, link)
        ui.stop()
        return ui.checks["leds"], ui.checks["led_status"], link

    def test_lamp_test_lights_every_led_then_turns_off(self):
        lamp, status, link = self.leds([0, 1, 2, 3, 4], [0, 1, 2, 4])
        self.assertEqual(lamp.status, PASS)
        self.assertEqual(link.sent[0], (fc_board.LAMP_TEST_CMD, fc_board.LAMP_TEST_SECONDS))
        self.assertEqual(link.sent[-1], (fc_board.LAMP_TEST_CMD, 0))
        self.assertEqual(status.status, PASS)
        self.assertIn("GPS off, as it should be without a 3D fix", status.detail)

    def test_dark_led_in_lamp_test_fails_with_its_pin(self):
        lamp, status, _ = self.leds([0, 2, 3, 4], [0, 2, 4])     # BARO dark
        self.assertEqual(lamp.status, FAIL)
        self.assertIn("PB14", lamp.fixes[0])
        self.assertEqual(status.status, PASS)                    # not blamed twice
        self.assertIn("BARO not compared", status.detail)

    def test_gps_lit_without_a_fix_is_wrong(self):
        _, status, _ = self.leds([0, 1, 2, 3, 4], [0, 1, 2, 3, 4])
        self.assertEqual(status.status, FAIL)
        self.assertIn("GPS", status.detail)
        self.assertIn("should be off", status.fixes[0])

    def test_gps_off_with_a_fix_is_wrong(self):
        _, status, _ = self.leds([0, 1, 2, 3, 4], [0, 1, 2, 4], fix_type=3)
        self.assertEqual(status.status, FAIL)
        self.assertIn("not swapped", status.fixes[0])

    def test_failed_sensor_led_off_is_correct(self):
        _, status, _ = self.leds([0, 1, 2, 3, 4], [1, 2, 4], imu=FAIL)
        self.assertEqual(status.status, PASS)

    def test_old_image_skips_the_lamp_test_but_checks_status(self):
        lamp, status, _ = self.leds([], [0, 1, 4], lamp=False)   # MAG off though the compass passed
        self.assertEqual(lamp.status, SKIP)
        self.assertEqual(status.status, FAIL)
        self.assertIn("PB12", status.fixes[0])


class BootloaderAndBluetoothTests(unittest.TestCase):
    def samba(self, line):
        # The bootloader answers 'V#' (after '#') with its version; the Tx firmware answers ERR.
        return "v1.1 [Arduino:XYZ] Altitude 1.0.0" if line == "#V#" else None

    def test_samba_version_detects_the_bootloader(self):
        fake = FakeSerial(self.samba)
        self.assertTrue(devices.samba_version("x", serial_factory=lambda *a, **k: fake).startswith("v1.1"))
        firmware = FakeSerial(lambda line: "ERR")
        self.assertIsNone(devices.samba_version("x", serial_factory=lambda *a, **k: firmware))

    def test_silent_m0_in_bootloader_points_to_the_crystal(self):
        checks = tx_board.make_checks()
        ui = Ui(checks)
        port = SimpleNamespace(device="/dev/fake-tx", serial_number="0123456789ABCDEF")
        silent = FakeSerial(lambda line: None)
        with mock.patch.object(devices, "tx_ports", return_value=[port]), \
                mock.patch.object(devices, "esp_ports", return_value=[]), \
                mock.patch.object(devices, "samba_version", return_value="v1.1 Altitude"), \
                mock.patch.object(tx_board, "open_config", return_value=None), \
                mock.patch.object(devices.LineDevice, "__init__",
                                  lambda self, dev, baud=115200, serial_factory=None: setattr(self, "ser", silent)):
            answer_prompts(ui, {"The M0 does not answer": "Stop test"})
            done = threading.Event()

            def work():
                try:
                    tx_board.run_safely(ui)
                finally:
                    ui.stop()
                    done.set()
            threading.Thread(target=work, daemon=True).start()
            self.assertTrue(done.wait(10))
        usb = {c.id: c for c in ui.results()}["usb"]
        self.assertEqual(usb.status, FAIL)
        self.assertIn("bootloader", usb.detail)
        self.assertIn("32.768 kHz crystal", usb.fixes[0])

    def test_bluetooth_fixes_mention_an_old_pairing(self):
        with mock.patch.object(devices, "mac_bluetooth_paired", return_value=True):
            self.assertIn("Forget This Device", tx_board.bluetooth_fixes()[0])
        with mock.patch.object(devices, "mac_bluetooth_paired", return_value=False):
            self.assertNotIn("Forget", tx_board.bluetooth_fixes()[0])

    def test_mac_pairing_parsing(self):
        out = ("Bluetooth Controller:\n  Connected:\n    Keyboard:\n  Not Connected:\n"
               "    Altitude RC Tx:\n      Address: 9A:64\n")
        with mock.patch.object(devices, "_mac_bluetooth_devices", return_value=out):
            self.assertTrue(devices.mac_bluetooth_paired("Altitude RC Tx"))
            self.assertFalse(devices.mac_bluetooth_connected("Altitude RC Tx"))


class FakeRx:
    """An Rx v9 receiver next to a bound transmitter that is being swept."""

    def __init__(self, bound=True, version=9):
        self.n = 0
        self.bound, self.version = bound, version

    def respond(self, line):
        if line != "STATUS":
            return None
        self.n += 1
        k = self.n
        sweep = 1000 + (k * 37) % 1001
        sw = 2000 if (k // 5) % 2 else 1000
        out = f" out={sweep},{3000 - sweep},{sweep},{sweep},{sw},{3000 - sw}" if self.version >= 9 else ""
        return (f"STATUS radio=OK bindMode=no bindPlug=no restartRequired=no stored={4321 if self.bound else 0} "
                f"rx={k * 10} accepted={k * 10 if self.bound else 0} rejected=0 pktBind=4321 rssi=-40 armed=yes "
                f"firmware=rx-v{self.version}-pwm-sbus sbus=PB22 sbusFrames=0{out}")


class RxRunTests(unittest.TestCase):
    def run_rx(self, rx, answers):
        ui = Ui(rx_board.make_checks())
        port = SimpleNamespace(device="/dev/fake-rx", serial_number="00AA11BB22CC33DD")
        fake = FakeSerial(rx.respond)
        with mock.patch.object(devices, "rx_ports", return_value=[port]), \
                mock.patch.object(devices, "fc_ports", return_value=[]), \
                mock.patch.object(devices.LineDevice, "__init__",
                                  lambda self, dev, baud=115200, serial_factory=None: setattr(self, "ser", fake)):
            answer_prompts(ui, answers, stop_after=40)
            done = threading.Event()

            def work():
                try:
                    rx_board.run_safely(ui)
                finally:
                    ui.skip_pending("not reached")
                    ui.stop()
                    done.set()
            threading.Thread(target=work, daemon=True).start()
            self.assertTrue(done.wait(40), "the Rx test did not finish")
        return {c.id: c for c in ui.results()}

    def test_bound_receiver_full_run_with_a_dead_ch6_servo(self):
        r = self.run_rx(FakeRx(), {"Servo outputs": {"button": "Done", "marked": [0, 1, 2, 3, 4]}})
        for cid in ("usb", "firmware", "radio_chip", "receive", "bind", "out_thr", "out_ail", "out_ele",
                    "out_rud", "out_ch5", "out_ch6"):
            self.assertEqual(r[cid].status, PASS, (cid, r[cid].detail))
        self.assertEqual(r["servos"].status, FAIL)
        self.assertIn("CH6", r["servos"].detail)

    def test_v8_receiver_skips_output_checks(self):
        r = self.run_rx(FakeRx(version=8), {"Servo outputs": {"button": "Skip", "marked": []}})
        self.assertEqual(r["firmware"].status, WARN)
        self.assertEqual(r["out_thr"].status, SKIP)
        self.assertEqual(r["servos"].status, SKIP)


class FcPieceTests(unittest.TestCase):
    def test_checks_and_test_pattern(self):
        from board_test import fc_board
        ids = [c.id for c in fc_board.make_checks()]
        self.assertEqual(len(ids), len(set(ids)))
        pattern = dict(zip([k for k, _, _ in fc_board.RC_CHANNELS], [1300, 1700, 900, 1600, 1050, 1100]))
        self.assertTrue(fc_board._is_test_pattern(pattern))
        pattern["chan3_raw"] = 1000
        self.assertFalse(fc_board._is_test_pattern(pattern))


class FakeYsAirborne:
    """A YELLOWSTONE under test running the airborne firmware with the board-test commands."""

    def __init__(self, ground=None, card=True, baro="OK", pa=84512, clock="crystal", new=False, flight=0):
        self.ground, self.card, self.baro, self.pa, self.clock = ground, card, baro, pa, clock
        self.new, self.flight = new, flight
        self.pings = 0

    def respond(self, line):
        if line == "INFO":
            if self.new:
                return (f"INFO role=airborne fw=airborne-2026.12.20 clock={self.clock} board_test "
                        f"flight={self.flight} fp=0a1b2c3d")
            return f"INFO role=airborne fw=airborne-2026.12.15 clock={self.clock} board_test"
        if line == "STATUS":
            return f"STATUS tx=3 pings={self.pings} lastping=1 pingrssi=-31 cutdowns=0 gps=OK running=1"
        if line == "GPS":
            return "GPS gps=OK fix=3 sats=9"
        if line == "SELFTEST":
            sd = "OK" if self.card else "NOCARD"
            return (f"SELFTEST gps=OK fix=0 sats=4 baro={self.baro} addr=0x76 pa={self.pa} tc=2250 "
                    f"lora=OK sd={sd} clock={self.clock}")
        if line == "SEND":
            if self.ground and self.new and self.flight != 0:
                # Paired with another flight: the reference reports it as foreign.
                self.ground.out.append(f"STATUS,FOREIGN_PACKET,{self.flight},rssi,-35,pa,{self.pa + 20},tx,7\n")
            elif self.ground:
                row = ["45.6"] * (28 if self.new else 24)
                row[9], row[16], row[17] = str(self.pa + 20), "-35", "7"
                self.ground.out.append(",".join(row) + "\n")
            return "SEND,OK"
        return None


class FakeYsGround:
    def __init__(self, uut=None, old=False, new=False):
        self.uut, self.old, self.new = uut, old, new
        self.serial = None

    def respond(self, line):
        if line == "INFO":
            if self.new:
                return "INFO role=ground fw=ground-2026.12.20 clock=crystal lora=OK flight=0 fp=0a1b2c3d"
            return "STATUS,UNKNOWN_COMMAND,INFO" if self.old else "INFO role=ground fw=ground-2026.12.15 clock=crystal"
        if line == "CMD,PING" and not self.old:
            self.uut.pings += 2
            return "STATUS,PING_SENT,1234,sent,4,timeouts,0"
        return None


class YellowstoneTests(unittest.TestCase):
    def port(self, device, serial):
        return SimpleNamespace(device=device, serial_number=serial, vid=0x1209, pid=0xA5C2, product="",
                               description="", manufacturer="")

    def run_ys(self, uut, ground, answers=None, reference="REF0000000000001", ports=None):
        ui = Ui(yellowstone_board.make_checks())
        fakes = {"/dev/uut": FakeSerial(uut.respond), "/dev/ref": FakeSerial(ground.respond)}
        if isinstance(uut, FakeYsAirborne):
            uut.ground = fakes["/dev/ref"]
        if isinstance(ground, FakeYsGround):
            ground.uut = uut
        ports = ports or [self.port("/dev/ref", "REF0000000000001"), self.port("/dev/uut", "UUT00000FF11312F")]
        saved = []
        with mock.patch.object(devices, "yellowstone_ports", return_value=ports), \
                mock.patch.object(devices, "yellowstone_reference_serial", return_value=reference), \
                mock.patch.object(devices, "save_yellowstone_reference", side_effect=saved.append), \
                mock.patch.object(devices, "samba_version", return_value=None), \
                mock.patch.object(devices.LineDevice, "__init__",
                                  lambda self, dev, baud=115200, serial_factory=None: setattr(self, "ser", fakes[dev])):
            answer_prompts(ui, answers or {}, stop_after=30)
            done = threading.Event()

            def work():
                try:
                    yellowstone_board.run_safely(ui)
                finally:
                    ui.skip_pending("not reached")
                    ui.stop()
                    done.set()
            threading.Thread(target=work, daemon=True).start()
            self.assertTrue(done.wait(30), "the YELLOWSTONE test did not finish")
        return {c.id: c for c in ui.results()}, saved

    def test_good_board_passes_everything(self):
        uut = FakeYsAirborne()
        r, _ = self.run_ys(uut, FakeYsGround())
        for cid, c in r.items():
            self.assertEqual(c.status, PASS, (cid, c.detail))
        self.assertIn("-35 dBm", r["lora_tx"].detail)

    def test_first_run_learns_the_reference(self):
        r, saved = self.run_ys(FakeYsAirborne(), FakeYsGround(), reference="")
        self.assertEqual(saved, ["REF0000000000001"])
        self.assertEqual(r["lora_rx"].status, PASS)

    def test_no_reference_skips_radio_checks(self):
        r, _ = self.run_ys(FakeYsAirborne(), FakeYsGround(), ports=[self.port("/dev/uut", "UUT00000FF11312F")])
        self.assertEqual(r["sd"].status, PASS)
        self.assertEqual(r["lora_tx"].status, SKIP)
        self.assertEqual(r["lora_rx"].status, SKIP)

    def test_new_firmware_passes_everything(self):
        r, _ = self.run_ys(FakeYsAirborne(new=True), FakeYsGround(new=True))
        for cid, c in r.items():
            self.assertEqual(c.status, PASS, (cid, c.detail))

    def test_board_paired_to_another_flight_still_passes_radio(self):
        r, _ = self.run_ys(FakeYsAirborne(new=True, flight=42), FakeYsGround(new=True))
        self.assertEqual(r["lora_tx"].status, PASS, r["lora_tx"].detail)
        self.assertEqual(r["lora_rx"].status, PASS, r["lora_rx"].detail)

    def test_mixed_radio_settings_skip_radio_checks(self):
        r, _ = self.run_ys(FakeYsAirborne(new=True), FakeYsGround())
        self.assertEqual(r["lora_tx"].status, SKIP)
        self.assertIn("reference", r["lora_tx"].detail)
        r, _ = self.run_ys(FakeYsAirborne(), FakeYsGround(new=True))
        self.assertEqual(r["lora_rx"].status, SKIP)
        self.assertIn("board under test", r["lora_rx"].detail)

    def test_old_reference_cannot_ping(self):
        r, _ = self.run_ys(FakeYsAirborne(), FakeYsGround(old=True))
        self.assertEqual(r["lora_tx"].status, PASS)
        self.assertEqual(r["lora_rx"].status, SKIP)

    def test_missing_card_offers_retry(self):
        uut = FakeYsAirborne(card=False)

        def insert():
            uut.card = True
            return "Retry"
        r, _ = self.run_ys(uut, FakeYsGround(), {"SD card": insert})
        self.assertEqual(r["sd"].status, PASS)

    def test_ground_firmware_on_the_board_under_test(self):
        r, _ = self.run_ys(FakeYsGround(), FakeYsGround())
        self.assertEqual(r["usb"].status, PASS)
        self.assertEqual(r["firmware"].status, FAIL)
        self.assertEqual(r["gps"].status, SKIP)

    def test_crystalless_build_warns(self):
        r, _ = self.run_ys(FakeYsAirborne(clock="crystalless"), FakeYsGround())
        self.assertEqual(r["crystal"].status, WARN)

    def test_selftest_evaluation(self):
        bad = yellowstone_board.evaluate_selftest(
            {"gps": "NONE", "baro": "OK", "pa": "2000", "tc": "2200", "lora": "FAIL", "sd": "READ"})
        self.assertEqual(bad["gps"][0], FAIL)
        self.assertEqual(bad["baro"][0], FAIL)
        self.assertEqual(bad["lora_chip"][0], FAIL)
        self.assertIn("read-back", bad["sd"][1])
        self.assertEqual(yellowstone_board.evaluate_selftest({"baro": "NONE"})["baro"][0], FAIL)

    def test_ground_row_parsing(self):
        row = ["0"] * 24
        row[9], row[16], row[17] = "84512", "-40", "12"
        self.assertEqual(yellowstone_board.parse_ground_row(",".join(row)),
                         {"pressure_pa": 84512, "rssi": -40, "packet": 12})
        self.assertIsNone(yellowstone_board.parse_ground_row("lat,lon," + "x," * 22))
        self.assertIsNone(yellowstone_board.parse_ground_row("STATUS,PING_SENT,1,sent,4,timeouts,0"))
        row28 = row + ["9", "17", "42", "0"]
        self.assertEqual(yellowstone_board.parse_ground_row(",".join(row28))["pressure_pa"], 84512)
        self.assertEqual(yellowstone_board.parse_ground_row("STATUS,FOREIGN_PACKET,42,rssi,-50,pa,84000,tx,9"),
                         {"pressure_pa": 84000, "rssi": -50, "packet": 9})

    def test_detect_skips_the_reference(self):
        ref, uut = self.port("/dev/ref", "REF1"), self.port("/dev/uut", "UUT1")
        with mock.patch.object(devices, "yellowstone_reference_serial", return_value="REF1"):
            self.assertIsNone(devices.detect_board([ref]))
            self.assertEqual(devices.detect_board([ref, uut]), "yellowstone")
        with mock.patch.object(devices, "yellowstone_reference_serial", return_value=""):
            self.assertEqual(devices.detect_board([ref]), "yellowstone")


if __name__ == "__main__":
    unittest.main()
