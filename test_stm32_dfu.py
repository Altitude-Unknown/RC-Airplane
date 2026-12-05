import struct
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import firmware_updater as updater
import stm32_dfu

BASE = 0x08000000
RealDfu = stm32_dfu.Stm32Dfu
SECTOR = 128 * 1024


class FakeDfuSe:
    """A minimal STM32 ROM DfuSe device: one internal-flash interface, 2 KB
    transfers, flash that is erased by 128 KB sectors and programmed in place."""

    def __init__(self, flash=None, transfer=2048):
        self.flash = bytearray(flash if flash is not None else b"\xff" * (2 * SECTOR))
        self.transfer = transfer
        self.address = BASE
        self.state = stm32_dfu._IDLE
        self.pending = None
        self.left = False
        self.erased = []

    # pyusb-like control transfers
    def ctrl_transfer(self, request_type, request, value, index, data_or_length, timeout):
        if request_type == 0x21:
            data = bytes(data_or_length)
            if request == stm32_dfu._DNLOAD:
                if value == 0 and not data:
                    self.pending = ("leave",)
                elif value == 0:
                    self.pending = ("cmd", data)
                else:
                    self.pending = ("write", value, data)
                self.state = stm32_dfu._DNBUSY
            elif request in (stm32_dfu._ABORT, stm32_dfu._CLRSTATUS):
                self.state = stm32_dfu._IDLE
            return len(data)
        if request == stm32_dfu._GETSTATUS:
            if self.state == stm32_dfu._DNBUSY:
                self._execute()
            return bytes([0, 1, 0, 0, self.state, 0])
        if request == stm32_dfu._UPLOAD:
            assert self.state in (stm32_dfu._IDLE, stm32_dfu._UPLOAD_IDLE)
            start = self.address - BASE + (value - 2) * self.transfer
            self.state = stm32_dfu._UPLOAD_IDLE
            return bytes(self.flash[start:start + data_or_length])
        raise AssertionError(request)

    def _execute(self):
        kind = self.pending[0]
        if kind == "cmd":
            code, address = struct.unpack("<BI", self.pending[1])
            if code == stm32_dfu._SET_ADDRESS:
                self.address = address
            elif code == stm32_dfu._ERASE:
                start = (address - BASE) // SECTOR * SECTOR
                self.flash[start:start + SECTOR] = b"\xff" * SECTOR
                self.erased.append(address)
        elif kind == "write":
            _, value, data = self.pending
            start = self.address - BASE + (value - 2) * self.transfer
            # Flash can only clear bits, so writing over unerased flash shows up.
            for i, byte in enumerate(data):
                self.flash[start + i] &= byte
        elif kind == "leave":
            self.left = True
            self.state = stm32_dfu._MANIFEST
            return
        self.state = stm32_dfu._DNLOAD_IDLE


def open_fake(fake):
    dfu = RealDfu(fake)
    dfu.interface, dfu.alt = 0, 0
    dfu.base, dfu.sectors = BASE, [SECTOR] * 16
    dfu.transfer_size = fake.transfer
    dfu.open = lambda: (dfu._to_idle(), dfu)[1]
    dfu.close = lambda: None
    return dfu


class Stm32DfuTests(unittest.TestCase):
    def install(self, fake, image, **kw):
        with mock.patch.object(stm32_dfu, "Stm32Dfu", lambda dev: open_fake(dev)):
            return stm32_dfu.install_bootloader(image, dev=fake, **kw)

    def test_layout_of_stm32h743(self):
        base, sectors = stm32_dfu.parse_layout("@Internal Flash   /0x08000000/16*128Kg")
        self.assertEqual(base, BASE)
        self.assertEqual(sectors, [SECTOR] * 16)

    def test_layout_with_mixed_sectors(self):
        _, sectors = stm32_dfu.parse_layout("@Internal Flash  /0x08000000/04*016Kg,01*064Kg,07*128Kg")
        self.assertEqual(sectors[:5], [16384] * 4 + [65536])
        self.assertEqual(len(sectors), 12)

    def test_writes_verifies_and_starts_bootloader_on_blank_chip(self):
        fake = FakeDfuSe()
        image = bytes(range(256)) * 72 + b"\x01\x02\x03\x04"  # 18436 bytes, not a flash-word multiple
        messages = []
        result = self.install(fake, image, progress=messages.append)
        self.assertTrue(result["written"])
        self.assertEqual(bytes(fake.flash[:len(image)]), image)
        self.assertEqual(bytes(fake.flash[len(image):len(image) + 28]), b"\xff" * 28)
        self.assertEqual(fake.erased, [BASE])
        self.assertTrue(fake.left)
        self.assertIn("Writing the bootloader 100%", messages)

    def test_refuses_a_chip_that_already_has_firmware(self):
        flash = bytearray(b"\xff" * (2 * SECTOR))
        flash[:4] = b"\x00\x00\x02\x20"  # a stack pointer: something is installed
        fake = FakeDfuSe(flash)
        with self.assertRaisesRegex(stm32_dfu.DfuError, "not a blank board"):
            self.install(fake, b"\x11" * 1000)
        self.assertEqual(fake.erased, [])
        self.assertEqual(bytes(fake.flash[:4]), b"\x00\x00\x02\x20")
        self.assertFalse(fake.left)

    def test_same_bootloader_already_present_is_just_started(self):
        image = b"\x5a" * 4096
        flash = bytearray(b"\xff" * (2 * SECTOR))
        flash[:len(image)] = image
        fake = FakeDfuSe(flash)
        result = self.install(fake, image)
        self.assertFalse(result["written"])
        self.assertEqual(fake.erased, [])
        self.assertTrue(fake.left)

    def test_refuses_image_larger_than_first_sector(self):
        fake = FakeDfuSe()
        with self.assertRaisesRegex(stm32_dfu.DfuError, "larger than the first flash sector"):
            self.install(fake, b"\x00" * (SECTOR + 1))
        self.assertEqual(fake.erased, [])

    def test_no_device_found(self):
        with mock.patch.object(stm32_dfu, "find_devices", return_value=[]):
            with self.assertRaisesRegex(stm32_dfu.DfuError, "No blank STM32"):
                stm32_dfu.install_bootloader(b"\x00")

    def test_two_devices_refused(self):
        with mock.patch.object(stm32_dfu, "find_devices", return_value=[object(), object()]):
            with self.assertRaisesRegex(stm32_dfu.DfuError, "More than one"):
                stm32_dfu.install_bootloader(b"\x00")

    def test_transfer_size_read_from_dfu_functional_descriptor(self):
        intf = mock.Mock(extra_descriptors=[9, 0x21, 0x0B, 0xFF, 0x00, 0x00, 0x04, 0x1A, 0x01])
        self.assertEqual(stm32_dfu._transfer_size(intf), 1024)


class BlankFlightControllerTests(unittest.TestCase):
    def test_bundled_bootloader_matches_pinned_checksum(self):
        data = updater._bundled_bootloader(65093)
        self.assertGreater(len(data), 1000)

    def test_bootloader_then_apj_on_new_port(self):
        fc = mock.Mock(device="/dev/fc-bl")
        calls = []
        with mock.patch.object(stm32_dfu, "install_bootloader",
                               side_effect=lambda image, progress=None: calls.append(len(image))), \
             mock.patch.object(updater, "flight_controller_ports", side_effect=[[], [fc], [fc]]), \
             mock.patch.object(updater, "flash_flight_controller",
                               return_value={"board_id": 65093, "board": "ASCENDFCRev2"}) as flash, \
             mock.patch.object(updater.time, "sleep"):
            result = updater.flash_blank_flight_controller({65093: "fw.apj"})
        self.assertEqual(result["board_id"], 65093)
        self.assertEqual(len(calls), 1)
        flash.assert_called_once()
        self.assertEqual(flash.call_args[0][:2], ({65093: "fw.apj"}, "/dev/fc-bl"))

    def test_refuses_firmware_for_a_board_without_bundled_bootloader(self):
        with mock.patch.object(stm32_dfu, "install_bootloader") as install:
            with self.assertRaisesRegex(updater.FirmwareUpdateError, "Nothing was written"):
                updater.flash_blank_flight_controller({65092: "v2.apj"})
        install.assert_not_called()

    def test_dfu_error_is_reported_and_apj_not_attempted(self):
        with mock.patch.object(stm32_dfu, "install_bootloader",
                               side_effect=stm32_dfu.DfuError("not a blank board")), \
             mock.patch.object(updater, "flight_controller_ports", return_value=[]), \
             mock.patch.object(updater, "flash_flight_controller") as flash:
            with self.assertRaisesRegex(updater.FirmwareUpdateError, "not a blank board"):
                updater.flash_blank_flight_controller({65093: "fw.apj"})
        flash.assert_not_called()

    def test_asks_for_replug_if_bootloader_never_appears(self):
        with mock.patch.object(stm32_dfu, "install_bootloader"), \
             mock.patch.object(updater, "flight_controller_ports", return_value=[]):
            with self.assertRaisesRegex(updater.FirmwareUpdateError, "Press its RESET"):
                updater.flash_blank_flight_controller({65093: "fw.apj"}, wait=0.3)

    def test_prompts_for_reset_while_waiting_for_bootloader(self):
        fc = mock.Mock(device="/dev/fc-bl")
        messages = []
        ports = iter([[], [], [], [fc]])
        with mock.patch.object(stm32_dfu, "install_bootloader"), \
             mock.patch.object(updater, "flight_controller_ports", side_effect=lambda: next(ports)), \
             mock.patch.object(updater, "flash_flight_controller", return_value={"board_id": 65093}), \
             mock.patch.object(updater.time, "sleep", side_effect=lambda s: None), \
             mock.patch.object(updater.time, "monotonic", side_effect=[0, 0, 0, 5, 5, 6, 6, 7]):
            updater.flash_blank_flight_controller({65093: "fw.apj"}, progress=messages.append)
        self.assertTrue(any("Press the flight controller's RESET" in m for m in messages))


if __name__ == "__main__":
    unittest.main()
