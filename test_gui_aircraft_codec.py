"""Aircraft settings codec coverage for the configurator."""
import unittest
from test_gui_model_codec import MemoryWorker
from fram_gui_models import ModelsStore

class AircraftCodecTests(unittest.TestCase):
    def test_codec_aircraft_types(self):
        store = ModelsStore(MemoryWorker())
        for kind in range(3):
            model = dict(name='Plane', bind_code=1, rates=[100]*4, expo=[0]*4,
                         dr_switch=0, active_rates=False, subtrim=[0]*4,
                         endpoints=[[1000,2000] for _ in range(4)], aircraft_type=kind,
                         vtail_rudder_reverse=bool(kind))
            store.write_model(0, model)
            decoded = store.read_model(0)
            self.assertEqual(decoded['aircraft_type'], kind)
            self.assertTrue(decoded['crc_ok'])
            self.assertEqual(decoded['vtail_rudder_reverse'], bool(kind))
        model['aircraft_type'] = 4
        with self.assertRaises(ValueError):
            store.write_model(0, model)

    def test_quad_model(self):
        from fram_gui_models import QUAD_TYPE, default_quad_model, validate_model_controls
        worker = MemoryWorker()
        store = ModelsStore(worker)
        model = default_quad_model("Quad")
        # A stray subtrim, mix or mode-linked rate never reaches a Quad model.
        model.update(subtrim=[175, -40, 30, 0], ail_to_rud_mix_enabled=True, ch5_rate_mode=1,
                     vtail_rudder_reverse=True)
        store.write_model(0, model)
        decoded = store.read_model(0)
        self.assertEqual(decoded['aircraft_type'], QUAD_TYPE)
        self.assertTrue(decoded['crc_ok'])
        self.assertEqual(decoded['subtrim'], [0, 0, 0, 0])
        self.assertFalse(decoded['ail_to_rud_mix_enabled'])
        self.assertFalse(decoded['vtail_rudder_reverse'])
        self.assertEqual(decoded['ch5_rate_mode'], 0)
        self.assertEqual((decoded['d10_function'], decoded['d7_function']), (2, 2))
        self.assertEqual(decoded['rates'], [100] * 4)
        self.assertEqual(decoded['expo'], [0] * 4)
        self.assertEqual(model['subtrim'], [175, -40, 30, 0])  # caller's dict untouched
        self.assertEqual(validate_model_controls(dict(model, subtrim=[5, 5, 5, 0]))['subtrim'], [0] * 4)

    def test_quad_needs_new_firmware(self):
        from fram_gui_models import default_quad_model
        worker = MemoryWorker()
        worker.device_info = {"button_channels": True, "mode_rates": True}
        with self.assertRaisesRegex(ValueError, "Quad"):
            ModelsStore(worker).write_model(0, default_quad_model())
        worker.device_info["quad_models"] = True
        ModelsStore(worker).write_model(0, default_quad_model())


if __name__ == "__main__":
    unittest.main()
