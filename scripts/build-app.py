#!/usr/bin/env python3
"""Generate menu bar icons, AppIcon.icns, and compile Panopticon.app."""
from __future__ import annotations

import argparse
import math
import plistlib
import shutil
import subprocess
import sys
import sysconfig
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw

PROJECT_DIR = Path(__file__).resolve().parent.parent
ASSETS_DIR = PROJECT_DIR / "panopticon" / "assets"
APP_DIR = PROJECT_DIR / "Panopticon.app"
MENU_POINTS = 20  # rumps sets the status image to 20 × 20 points.
RETINA_SCALE = 2
SUPERSAMPLE = 12


def _draw_eye_shape(draw: ImageDraw.ImageDraw, cx: float, cy: float, rx: float, ry: float, stroke: int, color) -> None:
    """Draw a clean geometric almond eye outline using two circular arcs."""
    # Upper and lower smooth Bezier-like eye contour sampled densely
    pts_top = []
    pts_bot = []
    steps = 80
    for i in range(steps + 1):
        t = i / steps
        x = cx - rx + 2 * rx * t
        # Smooth almond curve: sin(pi * t)^0.85 gives crisp pointed corners
        y_off = ry * (math.sin(math.pi * t) ** 0.85)
        pts_top.append((x, cy - y_off))
        pts_bot.append((x, cy + y_off))
    draw.line(pts_top, fill=color, width=stroke, joint="curve")
    draw.line(pts_bot, fill=color, width=stroke, joint="curve")


def draw_menubar_icon(variant: str, scale: int) -> Image.Image:
    """Simplify the CRT mark to two offset bands and a legible status glyph."""
    size = MENU_POINTS * SUPERSAMPLE
    image = Image.new("RGBA", (size, size))
    draw = ImageDraw.Draw(image)
    ink = "#1D100F"
    red, amber, gold = "#FF503A", "#FFAB3C", "#FFE492"
    muted = variant in ("stopped", "snoozed", "inactive")
    outer_color, inner_color = ("#898584", "#C1BCBA") if muted else (red, amber)

    def pixels(points):
        return [(round(x * SUPERSAMPLE), round(y * SUPERSAMPLE)) for x, y in points]

    def stroke(points, color, width):
        draw.line(pixels(points), fill=color, width=round(width * SUPERSAMPLE), joint="curve")

    def disc(radius, color):
        center = MENU_POINTS / 2
        lo, hi = center - radius, center + radius
        draw.ellipse(pixels([(lo, lo), (hi, hi)]), fill=color)

    # The logo's top rail exits right and the bottom rail exits left.
    # Use the same contour rotated through 180° so their tips interlock.
    outer = [
        (19.5, 4), (10, 4), (8.2, 4.15), (6.6, 4.6), (5.2, 5.35),
        (4, 6.3), (1.95, 8.45), (1.5, 9.15), (1.35, 10), (1.5, 10.85),
        (1.95, 11.55), (3.6, 13.2),
    ]
    inner = [
        (19.5, 6.15), (10, 6.15), (8.55, 6.27), (7.25, 6.65), (6.1, 7.3),
        (5.3, 7.95), (3.65, 9.7), (3.55, 10), (3.65, 10.3), (6.55, 13.2),
    ]

    def mirrored(points):
        return [(MENU_POINTS - x, MENU_POINTS - y) for x, y in points]

    # A narrow dark edge keeps the warm bands distinct on light menu bars.
    draw.polygon(pixels(outer[1:] + mirrored(outer[1:])), fill=ink)
    band_width = 1.35
    bands = [(outer, outer_color), (inner, inner_color)]
    for rail, _ in bands:
        for path in (rail, mirrored(rail)):
            stroke(path, ink, 2 * band_width)
    for rail, color in bands:
        for path in (rail, mirrored(rail)):
            stroke(path, color, band_width)

    # Clip the diagonal tips flush, leaving a sliver of space below each rail.
    for path in (inner, mirrored(inner)):
        bar = path[:2]
        stroke(bar, ink, 2 * band_width)
        stroke(bar, inner_color, band_width)

    # Cover the pupil and rails so the status symbols read clearly at 20 points.
    if variant == "stopped":
        draw.rounded_rectangle(pixels([(2.5, 2.5), (17.5, 17.5)]), 3 * SUPERSAMPLE, ink)
        draw.rounded_rectangle(pixels([(4, 4), (16, 16)]), SUPERSAMPLE, red)
    elif variant == "snoozed":
        draw.rounded_rectangle(pixels([(2.5, 1.5), (17.5, 18.5)]), 2 * SUPERSAMPLE, ink)
        for x in (4, 12):
            draw.rounded_rectangle(pixels([(x, 3), (x + 4, 17)]), SUPERSAMPLE, gold)
    elif variant == "error":
        stroke([(8, 8), (12, 12)], gold, 1.55)
        stroke([(8, 12), (12, 8)], gold, 1.55)
    elif variant == "alert":
        # Leave a two-point gap so the dot stays distinct even at 1x.
        disc(9.5, red)
        disc(8, ink)
        draw.rounded_rectangle(pixels([(8, 3), (12, 11)]), SUPERSAMPLE, "white")
        draw.ellipse(pixels([(8, 13), (12, 17)]), fill="white")
    else:
        disc(2.75, "#F1EFEE" if muted else gold)
        disc(1.7, ink)
        if variant == "default":
            disc(1, gold)

    target = MENU_POINTS * scale
    return image.resize((target, target), Image.Resampling.LANCZOS)


def draw_app_icon(size: int = 1024) -> Image.Image:
    """Mask the retro-futuristic master icon into a crisp macOS squircle with subtle rim highlight."""
    master_path = ASSETS_DIR / "app_icon_master.png"
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    pad = int(size * 0.08)
    inner = size - 2 * pad
    radius = int(inner * 0.225)

    mask = Image.new("L", (size, size), 0)
    mdraw = ImageDraw.Draw(mask)
    mdraw.rounded_rectangle([pad, pad, size - pad, size - pad], radius=radius, fill=255)

    if master_path.exists():
        with Image.open(master_path) as src:
            fitted = src.convert("RGBA").resize((inner, inner), Image.Resampling.LANCZOS)
        canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        canvas.paste(fitted, (pad, pad))
        img.paste(canvas, (0, 0), mask)
        # Subtle warm glass rim so the dark CRT edge stays defined on dark backgrounds
        draw.rounded_rectangle(
            [pad + 2, pad + 2, size - pad - 2, size - pad - 2],
            radius=radius - 1,
            outline=(255, 165, 90, 65),
            width=max(2, int(size * 0.006)),
        )
        return img

    # Fallback programmatic icon if master artwork is missing
    draw.rounded_rectangle([pad, pad, size - pad, size - pad], radius=radius, fill=(14, 18, 32, 255))
    _draw_eye_shape(draw, size / 2, size / 2, size * 0.30, size * 0.19, max(8, int(size * 0.036)), (240, 245, 255, 255))
    return img


def build_assets() -> None:
    ASSETS_DIR.mkdir(parents=True, exist_ok=True)
    for variant in ("default", "loading", "alert", "stopped", "snoozed", "inactive", "error"):
        draw_menubar_icon(variant, 1).save(ASSETS_DIR / f"eye_{variant}.png")
        draw_menubar_icon(variant, RETINA_SCALE).save(ASSETS_DIR / f"eye_{variant}@2x.png")
    # Save a 128x128 badge icon for the custom toast notification banner
    draw_app_icon(256).resize((128, 128), Image.Resampling.LANCZOS).save(ASSETS_DIR / "app_icon_128.png")
    print(f"Generated menu bar and toast icons in {ASSETS_DIR}")


def build_icns(dest_icns: Path) -> None:
    base = draw_app_icon(1024)
    with tempfile.TemporaryDirectory() as td:
        iconset = Path(td) / "AppIcon.iconset"
        iconset.mkdir()
        sizes = [
            (16, "icon_16x16.png"),
            (32, "icon_16x16@2x.png"),
            (32, "icon_32x32.png"),
            (64, "icon_32x32@2x.png"),
            (128, "icon_128x128.png"),
            (256, "icon_128x128@2x.png"),
            (256, "icon_256x256.png"),
            (512, "icon_256x256@2x.png"),
            (512, "icon_512x512.png"),
            (1024, "icon_512x512@2x.png"),
        ]
        for sz, fname in sizes:
            base.resize((sz, sz), Image.Resampling.LANCZOS).save(iconset / fname)
        subprocess.run(
            ["iconutil", "-c", "icns", str(iconset), "-o", str(dest_icns)],
            check=True,
        )
    print(f"Built {dest_icns}")


def build_launcher_binary(dest_bin: Path) -> None:
    venv_python = PROJECT_DIR / ".venv" / "bin" / "python"
    include_dir = sysconfig.get_path("include")
    lib_dir = sysconfig.get_config_var("LIBDIR")
    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}"

    c_source = f"""
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <stdio.h>
#include <unistd.h>

int main(int argc, char *argv[]) {{
    if (chdir("{PROJECT_DIR}") != 0) {{
        perror("chdir({PROJECT_DIR}) failed");
        return 1;
    }}

    PyStatus status;
    PyConfig config;
    PyConfig_InitPythonConfig(&config);
    // Let Panopticon parse its own flags, such as --help and --set-context.
    config.parse_argv = 0;

    status = PyConfig_SetBytesString(&config, &config.executable, "{venv_python}");
    if (PyStatus_Exception(status)) {{
        PyConfig_Clear(&config);
        Py_ExitStatusException(status);
    }}

    status = PyConfig_SetBytesArgv(&config, argc, argv);
    if (PyStatus_Exception(status)) {{
        PyConfig_Clear(&config);
        Py_ExitStatusException(status);
    }}

    status = Py_InitializeFromConfig(&config);
    PyConfig_Clear(&config);
    if (PyStatus_Exception(status)) {{
        Py_ExitStatusException(status);
    }}

    int rc = PyRun_SimpleString("from panopticon.main import main; main()");
    if (Py_FinalizeEx() < 0) {{
        return 120;
    }}
    return rc == 0 ? 0 : 1;
}}
"""
    with tempfile.TemporaryDirectory() as td:
        src_file = Path(td) / "launcher.c"
        src_file.write_text(c_source, encoding="utf-8")
        cmd = [
            "clang",
            "-O2",
            str(src_file),
            f"-I{include_dir}",
            f"-L{lib_dir}",
            f"-Wl,-rpath,{lib_dir}",
            f"-lpython{py_ver}",
            "-o",
            str(dest_bin),
        ]
        subprocess.run(cmd, check=True)
    print(f"Compiled native launcher {dest_bin}")


def build_app_bundle() -> None:
    # Build into a staging bundle first so a failed build never destroys a working Panopticon.app
    staging = PROJECT_DIR / ".Panopticon.app.staging"
    if staging.exists():
        shutil.rmtree(staging)

    contents = staging / "Contents"
    macos_dir = contents / "MacOS"
    res_dir = contents / "Resources"
    macos_dir.mkdir(parents=True)
    res_dir.mkdir(parents=True)

    plist = {
        "CFBundleName": "Panopticon",
        "CFBundleDisplayName": "Panopticon",
        "CFBundleIdentifier": "local.panopticon.app",
        "CFBundleVersion": "0.2.0",
        "CFBundleShortVersionString": "0.2.0",
        "CFBundleExecutable": "Panopticon",
        "CFBundleIconFile": "AppIcon",
        "CFBundlePackageType": "APPL",
        "LSUIElement": True,
        "NSHighResolutionCapable": True,
        "NSScreenCaptureUsageDescription": "Panopticon captures screenshots locally to keep you focused.",
        "NSMicrophoneUsageDescription": (
            "Orwell Mode listens while watching and keeps the latest 30 seconds in memory "
            "to check for off-topic conversation. Panopticon does not save recordings."
        ),
        "NSSpeechRecognitionUsageDescription": (
            "Panopticon transcribes recent speech on this Mac for local focus checks. "
            "It does not save transcripts."
        ),
        "NSCameraUsageDescription": (
            "Orwell Mode takes a camera snapshot during focus checks to detect phone use. "
            "Panopticon analyzes it locally and does not save the camera image."
        ),
    }
    with open(contents / "Info.plist", "wb") as f:
        plistlib.dump(plist, f)

    build_icns(res_dir / "AppIcon.icns")
    build_launcher_binary(macos_dir / "Panopticon")

    subprocess.run(
        ["codesign", "--force", "--deep", "--sign", "-", str(staging)],
        check=True,
    )

    if APP_DIR.exists():
        shutil.rmtree(APP_DIR)
    staging.rename(APP_DIR)
    print(f"Signed and ready: {APP_DIR}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--assets-only",
        action="store_true",
        help="Regenerate menu bar and toast icons without re-signing the app.",
    )
    args = parser.parse_args()
    build_assets()
    if not args.assets_only:
        build_app_bundle()
