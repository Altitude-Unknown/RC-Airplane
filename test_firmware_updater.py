import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import firmware_updater as updater


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload
        self.offset = 0

    def __enter__(self): return self
    def __exit__(self, *args): return False
    def read(self, size=-1):
        if isinstance(self.payload, bytes):
            if size < 0:
                result, self.payload = self.payload, b""
                return result
            result, self.payload = self.payload[:size], self.payload[size:]
            return result
        return json.dumps(self.payload).encode()


class FirmwareUpdaterTests(unittest.TestCase):
    def test_release_packager_includes_receiver_uf2(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            samd = root / "tx.bin"
            esp = root / "esp.bin"
            receiver = root / "rx.bin"
            output = root / "out"
            samd.write_bytes(b"tx")
            esp.write_bytes(b"esp")
            receiver.write_bytes(b"rx")
            subprocess.run([
                sys.executable, "tools/package_transmitter_firmware.py",
                "--samd-bin", str(samd),
                "--esp-merged-bin", str(esp),
                "--receiver-bin", str(receiver),
                "--version", "test",
                "--output", str(output),
            ], check=True)
            manifest = json.loads(
                (output / "transmitter-firmware-manifest.json").read_text()
            )
            receiver_info = manifest["boards"]["receiver_samd21"]
            self.assertEqual(receiver_info["asset"], "altitude-unknown-rx-v4-samd21.uf2")
            self.assertTrue((output / receiver_info["asset"]).is_file())
            self.assertEqual(receiver_info["serial_asset"], "altitude-unknown-rx-v4-samd21.bin")
            self.assertTrue((output / receiver_info["serial_asset"]).is_file())

    def test_fetch_latest_firmware_validates_manifest(self):
        images = {"samd21": b"samd", "esp32c3": b"esp", "receiver_samd21": b"rx"}
        assets = [{"name": updater.MANIFEST_ASSET_NAME, "browser_download_url": "manifest"}]
        boards = {}
        for target, content in images.items():
            asset = target + (".bin" if target == "esp32c3" else ".uf2")
            assets.append({"name": asset, "browser_download_url": "url-" + target})
            boards[target] = {"asset": asset, "sha256": hashlib.sha256(content).hexdigest()}
            if target == "receiver_samd21":
                assets.append({"name": "rx.bin", "browser_download_url": "url-rx-bin"})
                boards[target].update(serial_asset="rx.bin", serial_sha256=hashlib.sha256(b"rxbin").hexdigest())
        release = {"tag_name": "v1", "assets": assets}
        manifest = {"schema": 1, "boards": boards}
        with mock.patch.object(
                updater, "_request_json",
                side_effect=lambda url, timeout: release if "latest" in url else manifest):
            result = updater.fetch_latest_firmware()
        self.assertEqual(result["tag"], "v1")
        self.assertEqual(result["manifest"]["boards"]["esp32c3"]["download_url"], "url-esp32c3")
        self.assertEqual(result["manifest"]["boards"]["receiver_samd21"]["serial_download_url"], "url-rx-bin")

    def test_download_rejects_bad_checksum(self):
        info = {"manifest": {"boards": {"samd21": {
            "asset": "samd.uf2", "download_url": "https://example.invalid/image", "sha256": "0" * 64
        }}}}
        with tempfile.TemporaryDirectory() as folder:
            destination = Path(folder) / "samd.uf2"
            with mock.patch.object(updater.urllib.request, "urlopen", return_value=FakeResponse(b"bad")):
                with self.assertRaisesRegex(updater.FirmwareUpdateError, "checksum"):
                    updater.download_firmware(info, "samd21", destination)
            self.assertFalse(destination.exists())

    def test_flash_samd_copies_only_to_uf2_drive(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            image = root / "firmware.uf2"
            image.write_bytes(b"UF2")
            mount = root / "mount"
            mount.mkdir()
            (mount / "INFO_UF2.TXT").write_text("UF2 Bootloader")
            updater.flash_samd_uf2(image, mount)
            self.assertEqual((mount / "ALTITUDE.UF2").read_bytes(), b"UF2")

    def test_enter_samd_uf2_uses_1200_baud_touch_then_waits(self):
        with mock.patch.object(updater, "request_samd_bootloader") as request, \
             mock.patch.object(updater, "uf2_mounts", return_value=[Path("/old")]), \
             mock.patch.object(updater, "wait_for_new_uf2_mount", return_value=Path("/new")) as wait:
            result = updater.enter_samd_uf2("/dev/receiver", timeout=7)
        request.assert_called_once_with("/dev/receiver")
        wait.assert_called_once_with([Path("/old")], timeout=7, poll_interval=0.25)
        self.assertEqual(result, Path("/new"))

    def test_enter_receiver_uf2_reuses_matching_mounted_bootloader(self):
        with mock.patch.object(updater, "receiver_uf2_mounts",
                               return_value=[Path("/Volumes/RCRXBOOT")]), \
             mock.patch.object(updater, "enter_samd_uf2") as enter:
            result = updater.enter_receiver_uf2("/dev/receiver")
        enter.assert_not_called()
        self.assertEqual(result, Path("/Volumes/RCRXBOOT"))

    def _mount_with_info(self, root, name, info):
        mount = Path(root) / name
        mount.mkdir()
        (mount / "INFO_UF2.TXT").write_text(info)
        return mount

    def test_transmitter_uf2_mounts_matches_tx_bootloader_only(self):
        with tempfile.TemporaryDirectory() as root:
            tx = self._mount_with_info(root, "RCTXBOOT",
                "UF2 Bootloader\r\nModel: RC Airplane TX M0\r\n"
                "Board-ID: SAMD21G18A-Altitude-RC-TX-M0-v0\r\n")
            rx = self._mount_with_info(root, "RCRXBOOT",
                "UF2 Bootloader\r\nModel: RC Airplane RX M0\r\n"
                "Board-ID: SAMD21G18A-Altitude-RC-RX-M0-v0\r\n")
            with mock.patch.object(updater, "uf2_mounts", return_value=[tx, rx]):
                self.assertEqual(updater.transmitter_uf2_mounts(), [tx])
                self.assertEqual(updater.receiver_uf2_mounts(), [rx])

    def test_enter_transmitter_uf2_reuses_bootloader_on_fresh_board(self):
        # A freshly bootloaded M0 has no application, so RCTXBOOT is already
        # mounted and a 1200-baud touch would never produce a new drive.
        with mock.patch.object(updater, "transmitter_uf2_mounts",
                               return_value=[Path("/Volumes/RCTXBOOT")]), \
             mock.patch.object(updater, "enter_samd_uf2") as enter:
            result = updater.enter_transmitter_uf2("/dev/tx")
        enter.assert_not_called()
        self.assertEqual(result, Path("/Volumes/RCTXBOOT"))

    def test_enter_transmitter_uf2_requests_bootloader_when_app_running(self):
        with mock.patch.object(updater, "transmitter_uf2_mounts", return_value=[]), \
             mock.patch.object(updater, "enter_samd_uf2",
                               return_value=Path("/Volumes/RCTXBOOT")) as enter:
            result = updater.enter_transmitter_uf2("/dev/tx", timeout=9)
        enter.assert_called_once_with("/dev/tx", timeout=9)
        self.assertEqual(result, Path("/Volumes/RCTXBOOT"))

    def test_wait_for_transmitter_uf2_accepts_remount_at_same_path(self):
        drive = Path("/Volumes/RCTXBOOT")
        with mock.patch.object(updater, "transmitter_uf2_mounts", return_value=[drive]), \
             mock.patch.object(updater, "uf2_mounts", return_value=[drive]):
            self.assertEqual(updater.wait_for_transmitter_uf2([drive], timeout=1), drive)

    def test_wait_for_transmitter_uf2_times_out_without_drive(self):
        with mock.patch.object(updater, "transmitter_uf2_mounts", return_value=[]), \
             mock.patch.object(updater, "uf2_mounts", return_value=[]):
            with self.assertRaises(updater.FirmwareUpdateError):
                updater.wait_for_transmitter_uf2(timeout=0.05, poll_interval=0.01)

    def test_enter_receiver_uf2_requests_bootloader_when_not_mounted(self):
        with mock.patch.object(updater, "receiver_uf2_mounts", return_value=[]), \
             mock.patch.object(updater, "enter_samd_uf2",
                               return_value=Path("/Volumes/RCRXBOOT")) as enter:
            result = updater.enter_receiver_uf2("/dev/receiver", timeout=6)
        enter.assert_called_once_with("/dev/receiver", timeout=6)
        self.assertEqual(result, Path("/Volumes/RCRXBOOT"))

    def test_receiver_samba_uses_automatic_touch_and_verified_binary(self):
        with tempfile.TemporaryDirectory() as folder:
            image = Path(folder) / "receiver.bin"
            image.write_bytes(b"firmware")
            waiting = mock.Mock(returncode=1, stdout="No device found", stderr="")
            completed = mock.Mock(returncode=0, stdout="Verify successful", stderr="")
            with mock.patch.object(updater, "request_samd_bootloader") as request, \
                 mock.patch.dict(sys.modules, {"serial": mock.Mock(Serial=mock.Mock(side_effect=Exception("legacy")))}), \
                 mock.patch.object(updater, "_bossac_path", return_value=Path("/tools/bossac")), \
                 mock.patch.object(updater.time, "sleep"), \
                 mock.patch.object(updater.subprocess, "run", side_effect=[waiting, completed]) as run:
                updater.flash_receiver_samba(image, "/dev/cu.usbmodem1101")
            request.assert_called_once_with("/dev/cu.usbmodem1101")
            command = run.call_args.args[0]
            self.assertIn("--port=cu.usbmodem1101", command)
            self.assertIn("--offset=0x2000", command)
            self.assertIn("-e", command)
            self.assertEqual(run.call_count, 2)

    def test_receiver_samba_never_probes_a_flight_controller(self):
        ports = [mock.Mock(device="/dev/cu.usbmodem1101", vid=0x239A, pid=0x800B),
                 mock.Mock(device="/dev/cu.usbmodem101", vid=0x1209, pid=0x5741)]
        with tempfile.TemporaryDirectory() as folder:
            image = Path(folder) / "receiver.bin"
            image.write_bytes(b"firmware")
            waiting = mock.Mock(returncode=1, stdout="No device found", stderr="")
            with mock.patch("serial.tools.list_ports.comports", return_value=ports), \
                 mock.patch.object(updater, "request_samd_bootloader"), \
                 mock.patch("serial.Serial", side_effect=Exception("legacy")), \
                 mock.patch.object(updater, "_bossac_path", return_value=Path("/tools/bossac")), \
                 mock.patch.object(updater.time, "sleep"), \
                 mock.patch.object(updater.time, "monotonic", side_effect=[0, 1, 2, 99]), \
                 mock.patch.object(updater.subprocess, "run", return_value=waiting) as run:
                with self.assertRaises(updater.FirmwareUpdateError):
                    updater.flash_receiver_samba(image, "/dev/cu.usbmodem1101")
            probed = {arg for call in run.call_args_list for arg in call.args[0] if arg.startswith("--port=")}
            self.assertEqual(probed, {"--port=cu.usbmodem1101"})

    def test_release_packager_reads_flight_controller_board_from_apj(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name, content in (("tx.bin", b"tx"), ("esp.bin", b"esp")):
                (root / name).write_bytes(content)
            apj = root / "arduplane.apj"
            apj.write_text(json.dumps({"magic": "APJFWv1", "board_id": 65093,
                                       "summary": "ASCENDFCRev2", "git_identity": "25c94416"}))
            subprocess.run([
                sys.executable, "tools/package_transmitter_firmware.py",
                "--samd-bin", str(root / "tx.bin"), "--esp-merged-bin", str(root / "esp.bin"),
                "--flight-controller-apj", str(apj), "--version", "test", "--output", str(root / "out"),
            ], check=True)
            manifest = json.loads((root / "out" / "transmitter-firmware-manifest.json").read_text())
            entry, = manifest["flight_controllers"]
            self.assertEqual((entry["board"], entry["board_id"]), ("ASCENDFCRev2", 65093))
            self.assertEqual(entry["asset"], "altitude-unknown-fc-ascendfcrev2-arduplane.apj")
            asset = root / "out" / entry["asset"]
            self.assertEqual(entry["sha256"], hashlib.sha256(asset.read_bytes()).hexdigest())

    def test_release_packager_keeps_quad_out_of_the_old_list(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name, content in (("tx.bin", b"tx"), ("esp.bin", b"esp")):
                (root / name).write_bytes(content)
            (root / "board").mkdir()
            plane, copter = root / "board" / "arduplane.apj", root / "board" / "arducopter.apj"
            plane.write_text(json.dumps({"magic": "APJFWv1", "board_id": 65093, "summary": "ASCENDFCRev2"}))
            copter.write_text(json.dumps({"magic": "APJFWv1", "board_id": 65093, "summary": "ASCENDFCQuad"}))
            subprocess.run([
                sys.executable, "tools/package_transmitter_firmware.py",
                "--samd-bin", str(root / "tx.bin"), "--esp-merged-bin", str(root / "esp.bin"),
                "--flight-controller-apj", str(plane), "--flight-controller-apj", str(copter),
                "--version", "test", "--output", str(root / "out"),
            ], check=True)
            manifest = json.loads((root / "out" / "transmitter-firmware-manifest.json").read_text())
            # Configurators up to 2026.12.12.1 flash every "flight_controllers" entry by board ID.
            self.assertEqual([e["vehicle"] for e in manifest["flight_controllers"]], ["ArduPlane"])
            self.assertEqual([(e["vehicle"], e["asset"]) for e in manifest["flight_controller_images"]],
                             [("ArduPlane", "altitude-unknown-fc-ascendfcrev2-arduplane.apj"),
                              ("ArduCopter", "altitude-unknown-fc-ascendfcquad-arducopter.apj")])

    def test_release_packager_rejects_unknown_vehicle_file(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name, content in (("tx.bin", b"tx"), ("esp.bin", b"esp")):
                (root / name).write_bytes(content)
            apj = root / "firmware.apj"
            apj.write_text(json.dumps({"magic": "APJFWv1", "board_id": 65093, "summary": "ASCENDFCRev2"}))
            run = subprocess.run([
                sys.executable, "tools/package_transmitter_firmware.py",
                "--samd-bin", str(root / "tx.bin"), "--esp-merged-bin", str(root / "esp.bin"),
                "--flight-controller-apj", str(apj), "--version", "test", "--output", str(root / "out"),
            ], capture_output=True, text=True)
            self.assertNotEqual(run.returncode, 0)

    def test_quad_images_are_chosen_by_vehicle(self):
        plane = {"board": "ASCENDFCRev2", "board_id": 65093, "vehicle": "ArduPlane",
                 "asset": "plane.apj", "sha256": "a" * 64}
        quad = {"board": "ASCENDFCQuad", "board_id": 65093, "vehicle": "ArduCopter",
                "asset": "quad.apj", "sha256": "b" * 64}
        result = self._release_with_flight_controllers([plane], ["plane.apj", "quad.apj"],
                                                       fc_images=[plane, quad])
        self.assertEqual([e["asset"] for e in updater.flight_controller_images(result, "ArduCopter")],
                         ["quad.apj"])
        self.assertEqual([e["asset"] for e in updater.flight_controller_images(result)], ["plane.apj"])
        with mock.patch.object(updater, "_download_verified", return_value=Path("/tmp/x.apj")) as download:
            images = updater.download_flight_controller_firmware(result, "ArduCopter")
        self.assertEqual(images, {65093: Path("/tmp/x.apj")})
        self.assertEqual(download.call_args.args[0], "url-quad.apj")

    def test_older_release_has_airplane_only(self):
        plane = {"board": "ASCENDFCRev2", "board_id": 65093, "asset": "plane.apj", "sha256": "a" * 64}
        result = self._release_with_flight_controllers([plane], ["plane.apj"])
        self.assertEqual(len(updater.flight_controller_images(result, "ArduPlane")), 1)
        self.assertEqual(updater.flight_controller_images(result, "ArduCopter"), [])
        with self.assertRaisesRegex(updater.FirmwareUpdateError, "no quad"):
            updater.download_flight_controller_firmware(result, "ArduCopter")

    def test_fetch_rejects_unknown_vehicle(self):
        entry = {"board": "X", "board_id": 1, "vehicle": "ArduSub", "asset": "fc.apj", "sha256": "a" * 64}
        with self.assertRaisesRegex(updater.FirmwareUpdateError, "flight controller"):
            self._release_with_flight_controllers([], ["fc.apj"], fc_images=[entry])

    def _release_with_flight_controllers(self, flight_controllers, fc_assets, fc_images=None):
        images = {"samd21": b"samd", "esp32c3": b"esp", "receiver_samd21": b"rx"}
        assets = [{"name": updater.MANIFEST_ASSET_NAME, "browser_download_url": "manifest"}]
        boards = {}
        for target, content in images.items():
            assets.append({"name": target, "browser_download_url": "url-" + target})
            boards[target] = {"asset": target, "sha256": hashlib.sha256(content).hexdigest()}
        assets += [{"name": name, "browser_download_url": "url-" + name} for name in fc_assets]
        release = {"tag_name": "v1", "assets": assets}
        manifest = {"schema": 1, "boards": boards, "flight_controllers": flight_controllers}
        if fc_images is not None:
            manifest["flight_controller_images"] = fc_images
        with mock.patch.object(updater, "_request_json",
                               side_effect=lambda url, timeout: release if "latest" in url else manifest):
            return updater.fetch_latest_firmware()

    def test_fetch_accepts_flight_controller_firmware(self):
        entry = {"board": "ASCENDFCRev2", "board_id": 65093, "asset": "fc.apj", "sha256": "a" * 64}
        result = self._release_with_flight_controllers([entry], ["fc.apj"])
        self.assertEqual(result["manifest"]["flight_controllers"][0]["download_url"], "url-fc.apj")

    def test_fetch_rejects_flight_controller_entry_without_board_id(self):
        entry = {"board": "ASCENDFCRev2", "asset": "fc.apj", "sha256": "a" * 64}
        with self.assertRaisesRegex(updater.FirmwareUpdateError, "flight controller"):
            self._release_with_flight_controllers([entry], ["fc.apj"])

    def test_flight_controller_ports_are_ardupilot_only(self):
        ports = [mock.Mock(device="/dev/rx", vid=0x239A, pid=0x800B),
                 mock.Mock(device="/dev/fc", vid=0x1209, pid=0x5741),
                 mock.Mock(device="/dev/other-pidcodes", vid=0x1209, pid=0x0001)]
        with mock.patch("serial.tools.list_ports.comports", return_value=ports):
            self.assertEqual([p.device for p in updater.flight_controller_ports()], ["/dev/fc"])

    def _fake_uploader(self, board_type, uploads):
        class FakeUploader:
            def __init__(self, port, *args):
                self.port_name, self.board_type = port, board_type
            def open(self): pass
            def identify(self): pass
            def send_reboot(self): return True
            def close(self): pass
            def upload(self, fw): uploads.append((self.port_name, fw.property("board_id")))
            def _uploader__reboot(self): uploads.append(("rebooted", None))
        return FakeUploader

    def _fake_apj(self, folder, board_id):
        path = Path(folder) / f"{board_id}.apj"
        path.write_text("{}")
        return path

    def test_flash_flight_controller_writes_image_matching_bootloader_board_id(self):
        uploads = []
        fake = mock.Mock(uploader=self._fake_uploader(65093, uploads),
                         firmware=lambda path: mock.Mock(property=lambda key, default=None: {
                             "board_id": int(Path(path).stem), "summary": "ASCENDFCRev2"}.get(key, default)))
        fc = mock.Mock(device="/dev/fc", vid=0x1209, pid=0x5741)
        with tempfile.TemporaryDirectory() as folder, \
             mock.patch.dict(sys.modules, {"ardupilot_uploader": fake}), \
             mock.patch.object(updater, "flight_controller_ports", return_value=[fc]):
            images = {board_id: self._fake_apj(folder, board_id) for board_id in (65092, 65093)}
            result = updater.flash_flight_controller(images, "/dev/fc")
        self.assertEqual(uploads, [("/dev/fc", 65093)])
        self.assertEqual(result, {"board_id": 65093, "board": "ASCENDFCRev2"})

    def test_flash_flight_controller_refuses_unknown_board(self):
        uploads = []
        fake = mock.Mock(uploader=self._fake_uploader(140, uploads),
                         firmware=lambda path: mock.Mock(property=lambda key, default=None: {
                             "board_id": int(Path(path).stem)}.get(key, default)))
        fc = mock.Mock(device="/dev/fc", vid=0x1209, pid=0x5741)
        with tempfile.TemporaryDirectory() as folder, \
             mock.patch.dict(sys.modules, {"ardupilot_uploader": fake}), \
             mock.patch.object(updater, "flight_controller_ports", return_value=[fc]):
            images = {65093: self._fake_apj(folder, 65093)}
            with self.assertRaisesRegex(updater.FirmwareUpdateError, "board ID 140"):
                updater.flash_flight_controller(images, "/dev/fc")
        self.assertEqual(uploads, [("rebooted", None)])

    def test_flash_flight_controller_rejects_non_ardupilot_port(self):
        with tempfile.TemporaryDirectory() as folder, \
             mock.patch.dict(sys.modules, {"ardupilot_uploader": mock.Mock(
                 firmware=lambda path: mock.Mock(property=lambda key, default=None: 65093))}), \
             mock.patch.object(updater, "flight_controller_ports", return_value=[]):
            with self.assertRaisesRegex(updater.FirmwareUpdateError, "ArduPilot"):
                updater.flash_flight_controller({65093: self._fake_apj(folder, 65093)}, "/dev/rx")


def _load_packager():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "package_transmitter_firmware", Path(__file__).parent / "tools" / "package_transmitter_firmware.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _samd21_app(size=1024):
    # Vector table: initial stack in SRAM, Thumb reset handler inside the app area.
    return (0x20008000).to_bytes(4, "little") + (0x2101).to_bytes(4, "little") + b"\x00" * (size - 8)


def _esp32c3_merged(chip_id=5, partition_table=True):
    image = bytearray(b"\xff" * 0x9000)
    image[0] = 0xE9
    image[12:14] = chip_id.to_bytes(2, "little")
    if partition_table:
        image[0x8000:0x8002] = b"\xAA\x50"
    return bytes(image)


class LocalFirmwareTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)

    def tearDown(self):
        self.folder.cleanup()

    def write(self, name, data):
        path = self.root / name
        path.write_bytes(data)
        return path

    def test_release_style_uf2_accepted_and_file_kept(self):
        uf2 = _load_packager().bin_to_uf2(_samd21_app())
        path = self.write("tx.uf2", uf2)
        for target in ("samd21", "receiver_samd21"):
            info = updater.validate_local_firmware(path, target)
            self.assertEqual(info["format"], "uf2")
            self.assertEqual(info["sha256"], hashlib.sha256(uf2).hexdigest())
        self.assertTrue(path.exists())

    def test_uf2_for_other_chip_family_rejected(self):
        uf2 = bytearray(_load_packager().bin_to_uf2(_samd21_app()))
        uf2[28:32] = (0xE48BFF56).to_bytes(4, "little")  # RP2040 family
        with self.assertRaisesRegex(updater.FirmwareUpdateError, "chip family"):
            updater.validate_local_firmware(self.write("x.uf2", bytes(uf2)), "samd21")

    def test_uf2_writing_bootloader_region_rejected(self):
        uf2 = _load_packager().bin_to_uf2(_samd21_app(), base_address=0x0)
        with self.assertRaisesRegex(updater.FirmwareUpdateError, "bootloader"):
            updater.validate_local_firmware(self.write("boot.uf2", uf2), "samd21")

    def test_non_uf2_data_rejected(self):
        with self.assertRaisesRegex(updater.FirmwareUpdateError, "UF2"):
            updater.validate_local_firmware(self.write("junk.uf2", b"\x00" * 512), "samd21")

    def test_transmitter_m0_requires_uf2(self):
        with self.assertRaisesRegex(updater.FirmwareUpdateError, ".uf2"):
            updater.validate_local_firmware(self.write("tx.bin", _samd21_app()), "samd21")

    def test_receiver_samba_bin_accepted(self):
        info = updater.validate_local_firmware(self.write("rx.bin", _samd21_app()), "receiver_samd21")
        self.assertEqual(info["format"], "sam-ba-bin")

    def test_receiver_bin_not_linked_at_0x2000_rejected(self):
        bad = (0x20008000).to_bytes(4, "little") + (0x0101).to_bytes(4, "little") + b"\x00" * 64
        with self.assertRaisesRegex(updater.FirmwareUpdateError, "0x2000"):
            updater.validate_local_firmware(self.write("rx.bin", bad), "receiver_samd21")

    def test_esp32c3_merged_image_accepted(self):
        info = updater.validate_local_firmware(self.write("esp.bin", _esp32c3_merged()), "esp32c3")
        self.assertEqual(info["format"], "merged-bin")

    def test_esp32c3_app_only_image_rejected(self):
        with self.assertRaisesRegex(updater.FirmwareUpdateError, "partition table"):
            updater.validate_local_firmware(
                self.write("app.bin", _esp32c3_merged(partition_table=False)), "esp32c3")

    def test_esp_image_for_other_chip_rejected(self):
        with self.assertRaisesRegex(updater.FirmwareUpdateError, "another chip"):
            updater.validate_local_firmware(self.write("esp32.bin", _esp32c3_merged(chip_id=0)), "esp32c3")

    def test_released_flight_controller_apj_accepted(self):
        apj = Path(__file__).parent / "flight_controller_firmware" / "ASCENDFCRev2" / "arduplane.apj"
        expected = json.loads(apj.read_text())["board_id"]
        info = updater.validate_local_firmware(apj, "flight_controller")
        self.assertEqual(info["board_id"], expected)

    def test_released_quad_apj_accepted(self):
        apj = Path(__file__).parent / "flight_controller_firmware" / "ASCENDFCRev2" / "arducopter.apj"
        info = updater.validate_local_firmware(apj, "flight_controller")
        self.assertEqual((info["board_id"], json.loads(apj.read_text())["summary"]), (65093, "ASCENDFCQuad"))

    def test_flight_controller_requires_apj(self):
        with self.assertRaisesRegex(updater.FirmwareUpdateError, ".apj"):
            updater.validate_local_firmware(self.write("fc.bin", b"x"), "flight_controller")

    def test_missing_file_rejected(self):
        with self.assertRaisesRegex(updater.FirmwareUpdateError, "not found"):
            updater.validate_local_firmware(self.root / "missing.uf2", "samd21")


class SamdPortKindTests(unittest.TestCase):
    """The configurator finds the transmitter and receiver by USB ID first, then by USB name."""

    @staticmethod
    def port(vid, pid, product=None, description=None, manufacturer=None):
        return mock.Mock(vid=vid, pid=pid, product=product, description=description, manufacturer=manufacturer)

    def test_new_pidcodes_ids(self):
        self.assertEqual(updater.samd_port_kind(self.port(0x1209, 0xA5C0, "Altitude RC TX M0")), "transmitter")
        self.assertEqual(updater.samd_port_kind(self.port(0x1209, 0xA5C1, "Altitude RC RX M0")), "receiver")
        # The bootloaders share the IDs and call themselves "RC Airplane TX/RX M0".
        self.assertEqual(updater.samd_port_kind(self.port(0x1209, 0xA5C0, "RC Airplane TX M0")), "transmitter")
        self.assertEqual(updater.samd_port_kind(self.port(None, None, "RC Airplane RX M0")), "receiver")

    def test_boards_flashed_before_the_change(self):
        self.assertEqual(updater.samd_port_kind(self.port(0x03EB, 0x2402, "Altitude RC TX M0")), "transmitter")
        self.assertEqual(updater.samd_port_kind(self.port(0x239A, 0x800B, "Feather M0")), "receiver")

    def test_other_devices_are_not_boards(self):
        fc = self.port(0x1209, 0x5741, "ArduPilot")
        self.assertEqual(updater.samd_port_kind(fc), "unknown")
        self.assertFalse(updater.is_samd_port(fc))
        self.assertFalse(updater.is_samd_port(self.port(0x303A, 0x1001, "USB JTAG/serial debug unit")))
        self.assertEqual(updater.samd_port_kind(self.port(0x1209, 0xA5C2, "YELLOWSTONE M0")), "unknown")
        self.assertTrue(updater.is_samd_port(self.port(0x1209, 0xA5C0, "Altitude RC TX M0")))


if __name__ == "__main__":
    unittest.main()
