# -*- mode: python ; coding: utf-8 -*-
# PyInstaller build for the ASCEND Board Test app (macOS .app, Windows .exe, Raspberry Pi / Linux).
#
#     python -m PyInstaller --clean --noconfirm "ASCEND Board Test.spec"
#
# Check the result with:  <app> --self-test
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules

ROOT = Path(SPECPATH)
sys.path.insert(0, str(ROOT))
from board_test import VERSION  # noqa: E402

IS_MAC = sys.platform == "darwin"
IS_WIN = sys.platform == "win32"
NAME = "ASCEND Board Test"

datas, binaries, hiddenimports = [], [], []


def collect(module):
    try:
        d, b, h = collect_all(module)
    except Exception:
        return
    datas.extend(d)
    binaries.extend(b)
    hiddenimports.extend(h)


# libusb for the flight controller's ArduPilot uploader helpers.
collect("libusb_package")
# bleak picks its Bluetooth backend at run time, so PyInstaller cannot see it.
hiddenimports += collect_submodules("bleak")
if IS_MAC:
    for module in ("objc", "Foundation", "CoreBluetooth", "libdispatch"):
        collect(module)
elif IS_WIN:
    for module in ("winrt", "bleak_winrt"):
        collect(module)
else:
    collect("dbus_fast")

FC = ROOT / "flight_controller_firmware" / "ASCENDFCRev2"
datas += [
    (str(FC / "factory-test.apj"), "flight_controller_firmware/ASCENDFCRev2"),
    (str(FC / "arduplane.apj"), "flight_controller_firmware/ASCENDFCRev2"),
    (str(ROOT / "assets" / "app_icons" / "ascend_board_test.png"), "assets/app_icons"),
]
hiddenimports += [
    "fc_board_test", "ardupilot_uploader", "firmware_updater", "usb.backend.libusb1",
    # mavutil imports its message definitions at run time.
    "pymavlink.dialects.v20.ardupilotmega", "pymavlink.dialects.v10.ardupilotmega",
    "pymavlink.dialects.v20.all", "pymavlink.dialects.v10.all",
]

a = Analysis(
    [str(ROOT / "ascend_board_test.py")],
    pathex=[str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pytest"],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)
icon = str(ROOT / "assets" / "app_icons" / ("ascend_board_test." + ("icns" if IS_MAC else "ico" if IS_WIN else "png")))

if IS_MAC:
    exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name=NAME, debug=False, strip=False, upx=False,
              console=False, argv_emulation=False, target_arch=None, codesign_identity=None,
              entitlements_file=None)
    coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name=NAME)
    app = BUNDLE(
        coll,
        name=f"{NAME}.app",
        icon=icon,
        bundle_identifier="com.altitudeunknown.ascendboardtest",
        info_plist={
            "CFBundleShortVersionString": VERSION,
            "CFBundleVersion": VERSION,
            "NSHighResolutionCapable": True,
            # macOS stops an app that uses Bluetooth without this text.
            "NSBluetoothAlwaysUsageDescription":
                "ASCEND Board Test looks for the transmitter's Bluetooth to check its ESP32.",
        },
    )
else:
    # One self-contained file for Windows and Raspberry Pi.
    exe = EXE(pyz, a.scripts, a.binaries, a.datas, [],
              name="ASCEND-Board-Test" if IS_WIN else NAME,
              debug=False, strip=False, upx=False, console=False, icon=icon)
