"""Filesystem locations for KeyTock's bundled resources."""

from __future__ import annotations

from pathlib import Path

APP_ROOT = Path(__file__).resolve().parent.parent
SOUNDS_DIR = APP_ROOT / "sounds"
ASSETS_DIR = APP_ROOT / "assets"
APP_ID = "io.github.keytock.KeyTock"
APP_NAME = "KeyTock"
VERSION = "1.1.0"

ICON_SVG = ASSETS_DIR / "keytock.svg"
ICON_256 = ASSETS_DIR / "keytock-256.png"
ICON_128 = ASSETS_DIR / "keytock-128.png"
ICON_64 = ASSETS_DIR / "keytock-64.png"
ICON_32 = ASSETS_DIR / "keytock-32.png"
ICON_24 = ASSETS_DIR / "keytock-24.png"

# Desaturated, crossed-out app icon shown in the window/menu while paused.
ICON_MUTED_SVG = ASSETS_DIR / "keytock-muted.svg"
ICON_MUTED_256 = ASSETS_DIR / "keytock-muted-256.png"
ICON_MUTED_128 = ASSETS_DIR / "keytock-muted-128.png"
ICON_MUTED_64 = ASSETS_DIR / "keytock-muted-64.png"
ICON_MUTED_32 = ASSETS_DIR / "keytock-muted-32.png"
ICON_MUTED_24 = ASSETS_DIR / "keytock-muted-24.png"

# Monochrome symbolic tray glyphs. The panel recolors these to black on light
# panels and white on dark panels; the muted one swaps waves for a slash.
ICON_TRAY_SVG = ASSETS_DIR / "keytock-symbolic.svg"
ICON_TRAY_256 = ASSETS_DIR / "keytock-symbolic-256.png"
ICON_TRAY_128 = ASSETS_DIR / "keytock-symbolic-128.png"
ICON_TRAY_64 = ASSETS_DIR / "keytock-symbolic-64.png"
ICON_TRAY_32 = ASSETS_DIR / "keytock-symbolic-32.png"
ICON_TRAY_24 = ASSETS_DIR / "keytock-symbolic-24.png"

ICON_TRAY_MUTED_SVG = ASSETS_DIR / "keytock-muted-symbolic.svg"
ICON_TRAY_MUTED_256 = ASSETS_DIR / "keytock-muted-symbolic-256.png"
ICON_TRAY_MUTED_128 = ASSETS_DIR / "keytock-muted-symbolic-128.png"
ICON_TRAY_MUTED_64 = ASSETS_DIR / "keytock-muted-symbolic-64.png"
ICON_TRAY_MUTED_32 = ASSETS_DIR / "keytock-muted-symbolic-32.png"
ICON_TRAY_MUTED_24 = ASSETS_DIR / "keytock-muted-symbolic-24.png"
