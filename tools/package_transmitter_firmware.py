#!/usr/bin/env python3
"""Create updater-ready firmware assets and their checksum manifest."""

import argparse
import hashlib
import json
import struct
from pathlib import Path


UF2_MAGIC_START0 = 0x0A324655
UF2_MAGIC_START1 = 0x9E5D5157
UF2_MAGIC_END = 0x0AB16F30
UF2_FLAG_FAMILY_ID = 0x00002000
SAMD21_FAMILY_ID = 0x68ED2B88
VEHICLE_FILES = {"arduplane": "ArduPlane", "arducopter": "ArduCopter"}


def bin_to_uf2(data, base_address=0x2000, payload_size=256):
    blocks = []
    block_count = (len(data) + payload_size - 1) // payload_size
    for block_number in range(block_count):
        payload = data[block_number * payload_size:(block_number + 1) * payload_size]
        payload = payload.ljust(payload_size, b"\0")
        header = struct.pack(
            "<IIIIIIII", UF2_MAGIC_START0, UF2_MAGIC_START1, UF2_FLAG_FAMILY_ID,
            base_address + block_number * payload_size, payload_size,
            block_number, block_count, SAMD21_FAMILY_ID,
        )
        blocks.append(header + payload + bytes(476 - payload_size) + struct.pack("<I", UF2_MAGIC_END))
    return b"".join(blocks)


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(128 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--samd-bin", required=True, type=Path)
    parser.add_argument("--esp-merged-bin", required=True, type=Path)
    parser.add_argument("--receiver-bin", type=Path)
    parser.add_argument("--flight-controller-apj", type=Path, action="append", default=[],
                        help="<board>/arduplane.apj or <board>/arducopter.apj to publish; repeat for each image")
    parser.add_argument("--version", required=True)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    samd_asset = args.output / "altitude-unknown-tx-v3-samd21.uf2"
    esp_asset = args.output / "altitude-unknown-tx-v3-esp32c3.bin"
    samd_asset.write_bytes(bin_to_uf2(args.samd_bin.read_bytes()))
    esp_asset.write_bytes(args.esp_merged_bin.read_bytes())
    manifest = {
        "schema": 1,
        "version": args.version,
        "boards": {
            "samd21": {"asset": samd_asset.name, "format": "uf2", "sha256": sha256(samd_asset)},
            "esp32c3": {"asset": esp_asset.name, "format": "merged-bin", "offset": "0x0", "sha256": sha256(esp_asset)},
        },
    }
    if args.receiver_bin:
        receiver_asset = args.output / "altitude-unknown-rx-v4-samd21.uf2"
        receiver_binary_asset = args.output / "altitude-unknown-rx-v4-samd21.bin"
        receiver_binary = args.receiver_bin.read_bytes()
        receiver_asset.write_bytes(bin_to_uf2(receiver_binary))
        receiver_binary_asset.write_bytes(receiver_binary)
        manifest["boards"]["receiver_samd21"] = {
            "asset": receiver_asset.name,
            "format": "uf2",
            "sha256": sha256(receiver_asset),
            "serial_asset": receiver_binary_asset.name,
            "serial_format": "sam-ba-bin",
            "serial_sha256": sha256(receiver_binary_asset),
        }
    # Each board can have one airplane and one quad image; the vehicle comes
    # from the file name (<board>/arduplane.apj, <board>/arducopter.apj).
    # "flight_controllers" keeps listing ArduPlane only, because configurators
    # up to 2026.12.12.1 flash every entry there by board ID and would put quad
    # firmware on an airplane. Newer ones read "flight_controller_images".
    images = []
    for apj in args.flight_controller_apj:
        vehicle = VEHICLE_FILES.get(apj.stem.lower())
        if vehicle is None:
            raise SystemExit(f"{apj}: name it arduplane.apj or arducopter.apj")
        metadata = json.loads(apj.read_text(encoding="utf-8"))
        board, board_id = metadata.get("summary"), metadata.get("board_id")
        if metadata.get("magic") != "APJFWv1" or not board or not isinstance(board_id, int):
            raise SystemExit(f"{apj} is not an ArduPilot firmware file with a board name and ID")
        if any(entry["board_id"] == board_id and entry["vehicle"] == vehicle for entry in images):
            raise SystemExit(f"More than one {vehicle} image for board ID {board_id}")
        asset = args.output / f"altitude-unknown-fc-{board.lower()}-{vehicle.lower()}.apj"
        asset.write_bytes(apj.read_bytes())
        images.append({
            "board": board,
            "board_id": board_id,
            "vehicle": vehicle,
            "asset": asset.name,
            "format": "apj",
            "git_identity": metadata.get("git_identity", ""),
            "sha256": sha256(asset),
        })
    if images:
        manifest["flight_controllers"] = [entry for entry in images if entry["vehicle"] == "ArduPlane"]
        manifest["flight_controller_images"] = images
    (args.output / "transmitter-firmware-manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
