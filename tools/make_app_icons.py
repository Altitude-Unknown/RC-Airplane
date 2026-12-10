#!/usr/bin/env python3
"""Make the color-coded Altitude Unknown app icons.

Every app keeps the Altitude Unknown mountain and wordmark on its own color,
with a large label so the apps are easy to tell apart in the Dock and taskbar.

    python3 tools/make_app_icons.py OUTPUT_DIR

writes, for each app, <key>.png (1024 px, for window icons and Linux),
<key>.ico (Windows) and, on macOS, <key>.icns (built with iconutil).
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

LOGO = Path(__file__).resolve().parent.parent / "assets" / "altitude_unknown_icon.png"

# key: (label, color). Keep the colors far apart; the label carries the meaning too.
APPS = {
    "rc_configurator": ("RC", (20, 90, 200)),
    "ascend_flight_control": ("FC", (0, 135, 90)),
    "ascend_board_test": ("TEST", (220, 110, 0)),
    "samd21_bootloader_flasher": ("BOOT", (120, 50, 170)),
    "yellowstone_ground_station": ("YS", (200, 160, 0)),
    "flight_kml_sectional_overlay": ("KML", (180, 30, 50)),
    "flight_lab_rc": ("SIM", (200, 40, 140)),
}

FONTS = [
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
]


def _font(size: int):
    for path in FONTS:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            pass
    raise SystemExit("No bold TrueType font found (Arial Bold or DejaVu Sans Bold).")


def _logo_art():
    src = Image.open(LOGO).convert("L")
    # The mountain, compass ring, ALTITUDE and UNKNOWN; stop above the small diamond.
    return ImageOps.autocontrast(src.crop((40, 45, 472, 362)))


def make_icon(label: str, color, size: int = 1024, inset: float = 16 / 512) -> Image.Image:
    """The icon on a transparent canvas. inset is the margin around the rounded square."""
    s = size
    im = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    margin = int(round(s * inset))
    body = s - 2 * margin
    bg = Image.new("RGB", (s, s))
    draw = ImageDraw.Draw(bg)
    for y in range(s):
        t = (y - margin) / body
        draw.line([(0, y), (s, y)], fill=tuple(max(0, min(255, int(v * (1.05 - 0.55 * t)))) for v in color))
    mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(mask).rounded_rectangle((margin, margin, s - margin, s - margin), int(body * 0.2), fill=255)
    im.paste(bg, (0, 0), mask)

    k = body / (512 - 32)          # the mockup was drawn on a 480 px body
    art = _logo_art()
    scale = min(380 * k / art.width, 272 * k / art.height)
    art = art.resize((int(art.width * scale), int(art.height * scale)), Image.LANCZOS)
    white = Image.new("RGBA", art.size, (255, 255, 255, 0))
    white.putalpha(art.point(lambda v: 0 if v < 40 else v))
    im.alpha_composite(white, ((s - art.width) // 2, int(margin + 24 * k)))

    draw = ImageDraw.Draw(im)
    font = _font(int((120 if len(label) <= 2 else 96 if len(label) <= 3 else 82) * k))
    w = draw.textlength(label, font=font)
    top, bottom = margin + 314 * k, margin + 444 * k
    draw.rounded_rectangle(((s - w) / 2 - 30 * k, top, (s + w) / 2 + 30 * k, bottom), int(40 * k),
                           fill=(255, 255, 255, 235))
    draw.text((s / 2, (top + bottom) / 2), label, font=font, fill=color, anchor="mm")
    return im


def write_icns(label: str, color, path: Path):
    """macOS icon. Apple's grid puts the rounded square at 824 of 1024 px."""
    if not shutil.which("iconutil"):
        print(f"  skipped {path.name} (iconutil is macOS-only)")
        return
    with tempfile.TemporaryDirectory() as tmp:
        iconset = Path(tmp) / "icon.iconset"
        iconset.mkdir()
        big = make_icon(label, color, 1024, inset=100 / 1024)
        for base in (16, 32, 128, 256, 512):
            big.resize((base, base), Image.LANCZOS).save(iconset / f"icon_{base}x{base}.png")
            big.resize((base * 2, base * 2), Image.LANCZOS).save(iconset / f"icon_{base}x{base}@2x.png")
        subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(path)], check=True)


def main():
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    for key, (label, color) in APPS.items():
        icon = make_icon(label, color)
        icon.save(out / f"{key}.png")
        icon.save(out / f"{key}.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128),
                                            (256, 256)])
        write_icns(label, color, out / f"{key}.icns")
        print(f"{key}: {label}")


if __name__ == "__main__":
    main()
