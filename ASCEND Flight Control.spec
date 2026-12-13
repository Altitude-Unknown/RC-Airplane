# -*- mode: python ; coding: utf-8 -*-
# PyInstaller build for ASCEND Flight Control (macOS .app, Windows .exe, Raspberry Pi / Linux).
#
#     python -m PyInstaller --clean --noconfirm "ASCEND Flight Control.spec"
#
# Needs tools/bossac (tools/bossac.exe on Windows) for the RC Configurator tab, as
# the release workflow stages it. Check the result with:  <app> --self-test
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules

ROOT = Path(SPECPATH)
APP = ROOT / "ascend_flight_control"
sys.path.insert(0, str(APP))
from version import APP_VERSION  # noqa: E402

IS_MAC = sys.platform == "darwin"
IS_WIN = sys.platform == "win32"
NAME = "ASCEND Flight Control"

esptool_datas, esptool_binaries, esptool_hiddenimports = collect_all("esptool")
# libusb for writing the bootloader to a blank flight controller over USB DFU
usb_datas, usb_binaries, usb_hiddenimports = collect_all("libusb_package")
bossac = ROOT / "tools" / ("bossac.exe" if IS_WIN else "bossac")

datas = esptool_datas + usb_datas + [
    (str(ROOT / "flight_controller_firmware" / "ASCENDFCRev2" / "ASCENDFCRev2_bl.bin"),
     "flight_controller_firmware/ASCENDFCRev2"),
    (str(ROOT / "assets" / "altitude_unknown_icon.png"), "assets"),
    (str(ROOT / "assets" / "app_icons" / "ascend_flight_control.png"), "assets/app_icons"),
    (str(APP / "param_metadata" / "ArduPlane.json"), "param_metadata"),
    (str(APP / "param_metadata" / "ArduCopter.json"), "param_metadata"),
]
binaries = esptool_binaries + usb_binaries + [(str(bossac), "tools")]
if IS_MAC:
    binaries.append((str(APP / "native" / "libascend_mac.dylib"), "native"))  # pinch + location

hiddenimports = esptool_hiddenimports + usb_hiddenimports + collect_submodules("tkintermapview") + [
    "usb.backend.libusb1", "stm32_dfu",
    # mavutil imports its message definitions at run time, so PyInstaller cannot see them.
    # The default dialect is "all" (it includes ardupilotmega); MAVLINK20=1 selects v20.
    "pymavlink.dialects.v20.all",
    "pymavlink.dialects.v10.all",
    # On Linux, PIL.ImageTk loads this helper by name to find Tk (map tiles and icons).
    "PIL._tkinter_finder",
]

a = Analysis(
    [str(APP / "ascend_flight_control.py")],
    pathex=[str(APP), str(ROOT)],  # ROOT holds the RC Configurator (fram_gui_models.py)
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
icon = str(ROOT / "assets" / "app_icons" / ("ascend_flight_control." + ("icns" if IS_MAC else "ico" if IS_WIN else "png")))

if IS_MAC:
    exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name=NAME, debug=False, strip=False, upx=False,
              console=False, argv_emulation=False, target_arch=None, codesign_identity=None,
              entitlements_file=None)
    coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name=NAME)
    app = BUNDLE(
        coll,
        name=f"{NAME}.app",
        icon=icon,
        bundle_identifier="com.altitudeunknown.ascendflightcontrol",
        info_plist={
            "CFBundleShortVersionString": APP_VERSION,
            "CFBundleVersion": APP_VERSION,
            "NSHighResolutionCapable": True,
            # Shown by macOS when the app first asks for the computer's location (map start).
            "NSLocationUsageDescription": "ASCEND Flight Control uses your location to open the map where you are.",
            "NSLocationWhenInUseUsageDescription": "ASCEND Flight Control uses your location to open the map where you are.",
        },
    )
else:
    # One self-contained file for Windows and Raspberry Pi.
    exe = EXE(pyz, a.scripts, a.binaries, a.datas, [],
              name="ASCEND-Flight-Control" if IS_WIN else NAME,
              debug=False, strip=False, upx=False, console=False, icon=icon)
