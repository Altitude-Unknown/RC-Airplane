"""Finding boards on USB, talking to them line by line, and Bluetooth scans."""
from __future__ import annotations

import asyncio
import re
import subprocess
import sys
import time

# pid.codes IDs shared by each board's bootloader and firmware; older IDs kept.
TX_M0_USB_IDS = {(0x1209, 0xA5C0), (0x03EB, 0x2402)}
RX_USB_IDS = {(0x1209, 0xA5C1), (0x239A, 0x800B)}
ARDUPILOT_USB_IDS = {(0x1209, 0x5740), (0x1209, 0x5741)}
YELLOWSTONE_USB_IDS = {(0x1209, 0xA5C2), (0x03EB, 0x2404)}
ESPRESSIF_VID = 0x303A

TX_BLE_NAME = "Altitude RC Tx"


def ports():
    from serial.tools import list_ports
    return list(list_ports.comports())


def _ids(p):
    return (p.vid, p.pid)


def tx_ports(all_ports=None):
    return [p for p in (all_ports or ports()) if _ids(p) in TX_M0_USB_IDS]


def esp_ports(all_ports=None):
    return [p for p in (all_ports or ports()) if p.vid == ESPRESSIF_VID]


def rx_ports(all_ports=None):
    out = []
    for p in (all_ports or ports()):
        text = " ".join(filter(None, (p.product, p.description, p.manufacturer))).lower()
        if _ids(p) in RX_USB_IDS or "altitude rc rx" in text:
            out.append(p)
    return out


def fc_ports(all_ports=None):
    return [p for p in (all_ports or ports()) if _ids(p) in ARDUPILOT_USB_IDS]


def yellowstone_ports(all_ports=None):
    return [p for p in (all_ports or ports()) if _ids(p) in YELLOWSTONE_USB_IDS]


def yellowstone_reference_serial() -> str:
    """USB serial of the YELLOWSTONE kept on the bench as the reference ground station."""
    from .core import data_dir
    try:
        return (data_dir() / "yellowstone_reference.txt").read_text().strip()
    except OSError:
        return ""


def save_yellowstone_reference(serial_number: str):
    from .core import data_dir
    (data_dir() / "yellowstone_reference.txt").write_text((serial_number or "").strip() + "\n")


def detect_board(all_ports=None):
    """Best guess of the board on USB: 'fc', 'tx', 'rx', 'yellowstone' or None.

    The flight controller has its own receiver, so a receiver port next to an
    ArduPilot port is the FC's. A receiver port alone is ambiguous on Rev.2
    boards (both ports rarely enumerate together); callers treat it as 'rx'.
    """
    all_ports = all_ports if all_ports is not None else ports()
    if fc_ports(all_ports):
        return "fc"
    if tx_ports(all_ports):
        return "tx"
    if rx_ports(all_ports):
        return "rx"
    reference = yellowstone_reference_serial()
    if any((p.serial_number or "") != reference or not reference for p in yellowstone_ports(all_ports)):
        # The reference ground station stays plugged in; only another board starts a test.
        return "yellowstone"
    return None


def short_serial(p) -> str:
    """A short board ID from the USB serial number (SAMD21 chip ID)."""
    sn = (getattr(p, "serial_number", None) or "").upper()
    sn = re.sub(r"[^0-9A-F]", "", sn)
    return sn[-8:] if sn else ""


class LineDevice:
    """A text-line serial device: write a command, read reply lines."""

    def __init__(self, device: str, baud: int = 115200, serial_factory=None):
        if serial_factory is None:
            import serial
            serial_factory = serial.Serial
        self.ser = serial_factory(device, baud, timeout=0.05, write_timeout=1)

    def close(self):
        try:
            self.ser.close()
        except Exception:
            pass

    def flush_input(self):
        try:
            self.ser.reset_input_buffer()
        except Exception:
            pass

    def send(self, line: str):
        self.ser.write((line + "\n").encode())

    def read_line(self, timeout: float):
        end = time.monotonic() + timeout
        buf = b""
        while time.monotonic() < end:
            chunk = self.ser.readline()
            if chunk:
                buf += chunk
                if buf.endswith(b"\n"):
                    return buf.decode(errors="replace").strip()
        return buf.decode(errors="replace").strip() or None

    def command(self, line: str, prefixes, timeout: float = 1.5):
        """Send a command and return the first reply line starting with a prefix."""
        if isinstance(prefixes, str):
            prefixes = (prefixes,)
        self.flush_input()
        self.send(line)
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            reply = self.read_line(max(0.05, end - time.monotonic()))
            if reply and reply.startswith(tuple(prefixes)):
                return reply
        return None


def fields(line: str | None) -> dict:
    """key=value pairs from a status line."""
    return dict(re.findall(r"(\w+)=(\S+)", line or ""))


# ---------------------------------------------------------------------------
# Bluetooth
# ---------------------------------------------------------------------------

def ble_available() -> bool:
    try:
        import bleak  # noqa: F401
        return True
    except Exception:
        return False


def ble_scan_for(name: str, seconds: float):
    """Scan for a BLE advertiser by name. Returns its RSSI (int) or None."""
    from bleak import BleakScanner

    async def scan():
        found = {}
        seen = asyncio.Event()

        def on_advert(device, adv):
            if (adv.local_name or device.name or "") == name:
                found["rssi"] = adv.rssi
                seen.set()

        async with BleakScanner(on_advert):
            try:
                await asyncio.wait_for(seen.wait(), seconds)
            except asyncio.TimeoutError:
                pass
        return found.get("rssi")

    return asyncio.run(scan())


def samba_version(device: str, serial_factory=None):
    """The SAMD21 bootloader's version string if the port is in the bootloader, else None.

    The Altitude bootloader speaks SAM-BA on its USB serial: commands run on
    '#', and the first letter since the last '#' is the command. The app only
    sends PING lines before this, so the leading '#' completes a harmless 'P'
    and 'V#' asks for the version. The Tx firmware just answers ERR.
    """
    dev = None
    try:
        dev = LineDevice(device, serial_factory=serial_factory)
        dev.flush_input()
        dev.ser.write(b"#V#\n")
        end = time.monotonic() + 1.0
        while time.monotonic() < end:
            line = dev.read_line(max(0.05, end - time.monotonic()))
            if line and line.startswith("v1.1"):
                return line
        return None
    except Exception:
        return None
    finally:
        if dev:
            dev.close()


def _mac_bluetooth_devices() -> str:
    if sys.platform != "darwin":
        return ""
    try:
        return subprocess.run(["system_profiler", "SPBluetoothDataType"], capture_output=True,
                              text=True, timeout=20).stdout
    except Exception:
        return ""


def mac_bluetooth_paired(name: str) -> bool:
    """macOS: is a device with this name paired but not connected?"""
    out = _mac_bluetooth_devices()
    return "Not Connected:" in out and name in out.split("Not Connected:", 1)[1]


def mac_bluetooth_connected(name: str) -> bool:
    """macOS: is a device with this name connected (a bonded Tx stops advertising)?"""
    out = _mac_bluetooth_devices()
    return bool(out) and name in out.split("Not Connected:")[0]
