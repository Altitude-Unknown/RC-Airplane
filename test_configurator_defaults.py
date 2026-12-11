#!/usr/bin/env python3
"""Configurator defaults: Trainer model, throttle without rates/expo, ESP32 role after flashing."""

import unittest

from fram_gui_models import (
    ModelsStore,
    THROTTLE_CH,
    TRAINER_MODEL_NAME,
    assign_esp_role,
    default_trainer_model,
    ensure_default_model,
    esp_role_after_flash,
    read_esp_role,
    validate_model_controls,
)
from test_gui_model_codec import MemoryWorker


class TrainerModelTests(unittest.TestCase):
    def test_blank_transmitter_gets_the_trainer_model(self):
        store = ModelsStore(MemoryWorker())
        added = ensure_default_model(store)
        self.assertIsNotNone(added)
        hdr = store.read_header()
        self.assertEqual(hdr["used_bitmap"] & 1, 1)
        self.assertEqual(hdr["active_slot"], 0)
        model = store.read_model(0)
        self.assertTrue(model["crc_ok"])
        self.assertEqual(model["name"], TRAINER_MODEL_NAME)
        # Rudder, aileron, elevator, throttle.
        self.assertEqual(model["rates"], [100, 30, 100, 100])
        self.assertEqual(model["expo"], [40, 40, 40, 0])
        self.assertEqual(model["bind_code"], added["bind_code"])
        self.assertTrue(1 <= model["bind_code"] <= 0x7FFF)

    def test_trainer_model_buttons_toggle_with_fbwa_low_full_rates(self):
        store = ModelsStore(MemoryWorker())
        ensure_default_model(store)
        model = store.read_model(0)
        self.assertEqual(model["d10_function"], 2)  # Channel 5 — Toggle
        self.assertEqual(model["d7_function"], 2)   # Channel 6 — Toggle
        self.assertEqual(model["ch5_rate_mode"], 1)  # FBWA at CH5 low — full surface rates

    def _store_with(self, info):
        worker = MemoryWorker()
        worker.device_info = info
        return ModelsStore(worker)

    def test_older_firmware_gets_the_trainer_model_without_buttons(self):
        store = self._store_with({"button_channels": False, "mode_rates": False})
        added = ensure_default_model(store)
        model = store.read_model(0)
        self.assertEqual((model["d10_function"], model["d7_function"], model["ch5_rate_mode"]), (0, 0, 0))
        self.assertEqual(added["d10_function"], 0)
        self.assertEqual(model["rates"], [100, 30, 100, 100])

    def test_student_radio_keeps_d10_for_training(self):
        store = self._store_with({"button_channels": True, "mode_rates": True, "radio_role": "STUDENT"})
        ensure_default_model(store)
        self.assertEqual(store.read_model(0)["d10_function"], 0)

    def test_existing_models_are_left_alone(self):
        store = ModelsStore(MemoryWorker())
        hdr = store.ensure_header()
        hdr["used_bitmap"] = 1 << 3
        store.write_header(hdr)
        self.assertIsNone(ensure_default_model(store))
        self.assertEqual(store.read_header()["used_bitmap"], 1 << 3)

    def test_bind_codes_are_random_and_never_zero(self):
        codes = {default_trainer_model()["bind_code"] for _ in range(50)}
        self.assertGreater(len(codes), 40)
        self.assertNotIn(0, codes)


class ThrottleShapingTests(unittest.TestCase):
    def model(self):
        return {"name": "T", "bind_code": 5, "rates": [80, 70, 60, 50], "expo": [10, 20, 30, 40],
                "dr_switch": 0, "active_rates": False, "subtrim": [0] * 4,
                "endpoints": [[1000, 2000] for _ in range(4)], "reverse": [False] * 4}

    def test_saved_throttle_is_always_full_rate_without_expo(self):
        store = ModelsStore(MemoryWorker())
        model = self.model()
        store.write_model(1, model)
        saved = store.read_model(1)
        self.assertEqual(saved["rates"], [80, 70, 60, 100])
        self.assertEqual(saved["expo"], [10, 20, 30, 0])
        self.assertEqual(model["rates"][THROTTLE_CH], 50)  # the caller's dict is not changed

    def test_validation_resets_throttle(self):
        checked = self.model()
        validate_model_controls(checked)
        self.assertEqual((checked["rates"][THROTTLE_CH], checked["expo"][THROTTLE_CH]), (100, 0))


class FakeEsp:
    """An ESP32 role service that fails a set number of opens, then answers."""

    def __init__(self, role="UNCONFIGURED", fail_opens=0, locked=False):
        self.role, self.fail_opens, self.locked = role, fail_opens, locked
        self.set_calls = []

    def factory(self):
        esp = self

        class Worker:
            def open(self, port):
                if esp.fail_opens:
                    esp.fail_opens -= 1
                    raise OSError("port busy")
                return {"role": esp.role, "mac": "9A"}

            def set_role(self, role):
                esp.set_calls.append(role)
                if esp.locked:
                    raise RuntimeError("Role change failed: ERR role_locked mode=FLIGHT")
                esp.role = role
                return {"role": role}

            def close(self):
                pass
        return Worker


class EspRoleTests(unittest.TestCase):
    def test_new_flash_becomes_master_and_student_stays_student(self):
        self.assertEqual(esp_role_after_flash(None), "MASTER")
        self.assertEqual(esp_role_after_flash("UNCONFIGURED"), "MASTER")
        self.assertEqual(esp_role_after_flash("MASTER"), "MASTER")
        self.assertEqual(esp_role_after_flash("STUDENT"), "STUDENT")

    def test_role_is_set_once_the_esp_is_back(self):
        esp = FakeEsp(fail_opens=2)
        status = assign_esp_role("/dev/x", "MASTER", timeout=5, worker_factory=esp.factory(), sleep=lambda s: None)
        self.assertEqual(status["role"], "MASTER")
        self.assertEqual(esp.set_calls, ["MASTER"])

    def test_a_role_that_survived_the_flash_is_kept(self):
        esp = FakeEsp(role="STUDENT")
        status = assign_esp_role("/dev/x", "MASTER", timeout=5, worker_factory=esp.factory(), sleep=lambda s: None)
        self.assertEqual(status["role"], "STUDENT")
        self.assertEqual(esp.set_calls, [])

    def test_locked_role_reports_why(self):
        esp = FakeEsp(locked=True)
        with self.assertRaisesRegex(RuntimeError, "role_locked"):
            assign_esp_role("/dev/x", "MASTER", timeout=0, worker_factory=esp.factory(), sleep=lambda s: None)

    def test_reading_the_role_before_flashing(self):
        self.assertEqual(read_esp_role("/dev/x", FakeEsp(role="STUDENT").factory()), "STUDENT")
        self.assertIsNone(read_esp_role("/dev/x", FakeEsp(fail_opens=1).factory()))

    def test_role_error_advice_names_the_cause(self):
        from fram_gui_models import role_error_advice
        self.assertIn("not hearing", role_error_advice("ERR role_locked mode=UNKNOWN"))
        self.assertIn("PB22", role_error_advice("ERR role_locked mode=UNKNOWN"))
        self.assertIn("running normally", role_error_advice("ERR role_locked mode=FLIGHT"))

    def test_both_processors_flash_the_esp32_first(self):
        import inspect, fram_gui_models
        source = inspect.getsource(fram_gui_models)
        self.assertIn('"tx_both": ["esp32c3", "samd21"]', source)


if __name__ == "__main__":
    unittest.main()
