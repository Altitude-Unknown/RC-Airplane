"""Write a bootloader to a blank STM32 through the chip's built-in USB DFU mode.

A newly assembled flight controller has nothing in flash, so it shows up as
"STM32 BOOTLOADER" / "DFU in FS Mode" (USB 0483:DF11) instead of a serial port.
This module speaks ST's DfuSe protocol (DFU 1.1 plus ST's commands, described in
ST application note AN3156) over libusb, so the configurator can install the
ArduPilot bootloader without dfu-util. After that, the board enumerates as an
ArduPilot bootloader and the normal .apj update takes over.

Only the STM32's internal-flash interface is opened, and only flash that is
blank at the bootloader's location is written.
"""
import re
import struct
import sys
import time

ST_DFU_ID = (0x0483, 0xDF11)

# DFU class requests
_DNLOAD, _UPLOAD, _GETSTATUS, _CLRSTATUS, _ABORT = 1, 2, 3, 4, 6
# DFU states
_IDLE, _DNBUSY, _DNLOAD_IDLE, _MANIFEST, _UPLOAD_IDLE, _ERROR = 2, 4, 5, 7, 9, 10
# ST DfuSe commands (sent as DNLOAD block 0)
_SET_ADDRESS, _ERASE = 0x21, 0x41

FLASH_BASE = 0x08000000


class DfuError(Exception):
    """A DFU step failed; the message is written for the person at the bench."""


def _backend():
    try:
        import libusb_package
        import usb.backend.libusb1
    except ImportError as exc:
        raise DfuError("USB support is missing. Reinstall the configurator, or run "
                       "'pip install pyusb libusb-package'.") from exc
    backend = usb.backend.libusb1.get_backend(find_library=libusb_package.find_library)
    if backend is None:
        raise DfuError("The USB library could not be loaded. Reinstall the configurator.")
    return backend


def _access_hint():
    if sys.platform.startswith("win"):
        return ("On Windows, the STM32 bootloader needs the WinUSB driver once: run Zadig, "
                "choose \"STM32 BOOTLOADER\", select WinUSB and click Install Driver. "
                "Then unplug and reconnect the board.")
    if sys.platform.startswith("linux"):
        return ("On Linux, allow access to USB 0483:df11 with a udev rule, for example "
                "SUBSYSTEM==\"usb\", ATTR{idVendor}==\"0483\", ATTR{idProduct}==\"df11\", "
                "MODE=\"0666\", then unplug and reconnect the board.")
    return "Unplug the board, reconnect it, and try again."


def find_devices():
    """Return the connected STM32 ROM DFU devices (pyusb device objects)."""
    import usb.core
    try:
        return list(usb.core.find(find_all=True, idVendor=ST_DFU_ID[0], idProduct=ST_DFU_ID[1],
                                  backend=_backend()))
    except DfuError:
        return []


def _string(dev, index):
    import usb.util
    try:
        return usb.util.get_string(dev, index) or ""
    except Exception:
        return ""


def parse_layout(name):
    """Parse a DfuSe memory description such as
    '@Internal Flash  /0x08000000/16*128Kg' into (base, [sector sizes])."""
    match = re.match(r"@[^/]*/\s*0x([0-9A-Fa-f]+)\s*/([^/]+)", name)
    if not match:
        raise DfuError(f"Unrecognized DFU memory layout: {name!r}")
    sectors = []
    for count, size, unit in re.findall(r"(\d+)\*(\d+)\s*([ KM]?)[a-g]", match.group(2)):
        sectors += [int(size) * {"K": 1024, "M": 1024 * 1024}.get(unit, 1)] * int(count)
    if not sectors:
        raise DfuError(f"Unrecognized DFU memory layout: {name!r}")
    return int(match.group(1), 16), sectors


class Stm32Dfu:
    """One STM32 ROM DFU device, opened on its internal-flash interface."""

    def __init__(self, dev, timeout_ms=5000):
        self.dev = dev
        self.timeout = timeout_ms
        self.interface = None
        self.alt = None
        self.transfer_size = 1024
        self.base = None
        self.sectors = []

    # ---- setup
    def open(self):
        import usb.core
        try:
            try:
                self.dev.set_configuration()
            except usb.core.USBError:
                pass  # already configured (macOS)
            cfg = self.dev.get_active_configuration()
            for intf in cfg:
                name = _string(self.dev, intf.iInterface)
                if name.startswith("@Internal Flash"):
                    self.interface, self.alt = intf.bInterfaceNumber, intf.bAlternateSetting
                    self.base, self.sectors = parse_layout(name)
                    self.transfer_size = _transfer_size(intf) or self.transfer_size
                    break
            if self.interface is None:
                raise DfuError("This DFU device has no internal-flash interface. Nothing was written.")
            import usb.util
            usb.util.claim_interface(self.dev, self.interface)
            self.dev.set_interface_altsetting(self.interface, self.alt)
        except usb.core.USBError as exc:
            raise DfuError(f"Could not open the STM32 bootloader ({exc}). {_access_hint()}") from exc
        self._to_idle()
        return self

    def close(self):
        import usb.util
        try:
            usb.util.dispose_resources(self.dev)
        except Exception:
            pass

    # ---- DFU primitives
    def _out(self, request, value, data=b""):
        return self.dev.ctrl_transfer(0x21, request, value, self.interface, data, self.timeout)

    def _in(self, request, value, length):
        return bytes(self.dev.ctrl_transfer(0xA1, request, value, self.interface, length, self.timeout))

    def status(self):
        raw = self._in(_GETSTATUS, 0, 6)
        if len(raw) < 6:
            raise DfuError("The STM32 bootloader sent a short status reply.")
        return raw[0], raw[1] | raw[2] << 8 | raw[3] << 16, raw[4]

    def _to_idle(self):
        status, _, state = self.status()
        if state == _ERROR:
            self._out(_CLRSTATUS, 0)
        elif state != _IDLE:
            self._out(_ABORT, 0)
        status, _, state = self.status()
        if state != _IDLE:
            raise DfuError(f"The STM32 bootloader is not ready (state {state}). Unplug and reconnect the board.")

    def _wait(self, what, limit=10.0):
        deadline = time.monotonic() + limit
        while True:
            status, poll_ms, state = self.status()
            if status != 0 or state == _ERROR:
                self._out(_CLRSTATUS, 0)
                raise DfuError(f"The STM32 bootloader reported an error during {what} (status {status}).")
            if state in (_DNLOAD_IDLE, _IDLE):
                return
            if time.monotonic() > deadline:
                raise DfuError(f"The STM32 bootloader timed out during {what}.")
            time.sleep(max(poll_ms, 1) / 1000)

    def _command(self, code, address, what):
        self._out(_DNLOAD, 0, struct.pack("<BI", code, address))
        self._wait(what)

    # ---- operations
    def erase_sector_at(self, address):
        self._command(_ERASE, address, f"erasing 0x{address:08X}")

    def write(self, address, data, progress=None):
        size = self.transfer_size
        for offset in range(0, len(data), size):
            self._command(_SET_ADDRESS, address + offset, "setting the address")
            self._out(_DNLOAD, 2, data[offset:offset + size])
            self._wait(f"writing 0x{address + offset:08X}")
            if progress:
                progress(min(offset + size, len(data)), len(data))
        self._to_idle()

    def read(self, address, length):
        self._command(_SET_ADDRESS, address, "setting the address")
        self._to_idle()
        size = self.transfer_size
        chunks = []
        for block in range((length + size - 1) // size):
            chunks.append(self._in(_UPLOAD, 2 + block, size))
        self._to_idle()
        return b"".join(chunks)[:length]

    def leave(self, address=FLASH_BASE):
        """Start the code at address. The device disconnects, so errors are expected."""
        try:
            self._command(_SET_ADDRESS, address, "setting the start address")
            self._out(_DNLOAD, 0, b"")
            self.status()
        except Exception:
            pass


def _transfer_size(intf):
    extra = bytes(getattr(intf, "extra_descriptors", b"") or b"")
    i = 0
    while i + 1 < len(extra):
        length, kind = extra[i], extra[i + 1]
        if length == 0:
            break
        if kind == 0x21 and length >= 7:
            return struct.unpack_from("<H", extra, i + 5)[0]
        i += length
    return None


def install_bootloader(image, dev=None, progress=None, flash_word=32):
    """Write image to the start of a blank STM32's flash, verify it, and start it.

    Refuses (and writes nothing) unless exactly one STM32 DFU device is connected,
    it exposes internal flash at 0x08000000, the image fits in the first sector,
    and that region is blank.
    """
    image = bytes(image)
    if dev is None:
        devices = find_devices()
        if not devices:
            raise DfuError("No blank STM32 (USB DFU device 0483:df11) was found.")
        if len(devices) > 1:
            raise DfuError("More than one STM32 DFU device is connected. Connect only one board.")
        dev = devices[0]
    dfu = Stm32Dfu(dev).open()
    try:
        if dfu.base != FLASH_BASE or not dfu.sectors:
            raise DfuError("This STM32's flash is not at 0x08000000. Nothing was written.")
        if len(image) > dfu.sectors[0]:
            raise DfuError("The bootloader is larger than the first flash sector. Nothing was written.")
        padded = image + b"\xff" * (-len(image) % flash_word)
        if progress:
            progress("Checking that the STM32 is blank…")
        current = dfu.read(FLASH_BASE, len(padded))
        if current == padded:
            if progress:
                progress("The bootloader is already installed. Starting it…")
            dfu.leave()
            return {"written": False}
        if current.count(0xFF) != len(current):
            raise DfuError("This STM32 already has firmware at its start, so it is not a blank board. "
                           "Nothing was written.")
        if progress:
            progress("Erasing the bootloader sector…")
        dfu.erase_sector_at(FLASH_BASE)
        dfu.write(FLASH_BASE, padded,
                  (lambda done, total: progress(f"Writing the bootloader {done * 100 // total}%"))
                  if progress else None)
        if progress:
            progress("Verifying the bootloader…")
        if dfu.read(FLASH_BASE, len(padded)) != padded:
            raise DfuError("The bootloader did not verify after writing. Unplug the board, "
                           "reconnect it, and try again.")
        dfu.leave()
        return {"written": True}
    finally:
        dfu.close()
