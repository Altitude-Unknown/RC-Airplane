The configurator can now flash a newly built ASCEND flight controller whose
chip is still blank.

## Flash a blank flight controller

A new ASCEND FC (V4, board target ASCENDFCRev2) has nothing on its STM32, so
it doesn't show up as a serial port. Until now, its bootloader had to be
written with `dfu-util` before the configurator could see the board. The
configurator now does the whole job:

1. Connect the flight controller's USB, hold **BOOT**, press and release
   **RESET**, then release **BOOT**.
2. In **Firmware Update**, choose **Flight controller (ArduPlane)**, click
   **Check GitHub**, then **Refresh Ports**.
3. Choose **Blank flight controller (STM32 USB DFU)** and click **Download and Flash Latest**.
4. When the status line asks, press **RESET** once (don't hold BOOT). The
   configurator then writes ArduPlane.

The configurator writes the ASCEND FC V4 bootloader, reads it back to check
it, waits for the board to restart, and writes the ArduPlane image through the
same board-ID check as a normal update. The bootloader is built into the app
(nothing extra to install), and its SHA-256 is checked before it's written.

It writes nothing if the chip already has firmware, if more than one blank
board is connected, or if the firmware isn't for the ASCEND FC V4.

**Windows:** the first time, the "STM32 BOOTLOADER" device needs the WinUSB
driver. Run [Zadig](https://zadig.akeo.ie/), choose **STM32 BOOTLOADER**,
select **WinUSB**, and click **Install Driver**. **Raspberry Pi:** a udev rule
for USB `0483:df11` may be needed; the configurator's message shows one.

Tested on four new ASCEND FC V4 boards on a Mac. Not yet tried on Windows or
a Raspberry Pi.

Firmware for the transmitter, receiver and flight controller is unchanged
from 2026.11.24.1.

Includes macOS Apple Silicon ARM64, Windows x64 and Raspberry Pi ARM64 apps,
plus firmware and the SHA-256 manifest.
