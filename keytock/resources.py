"""Filesystem locations for KeyTock's bundled resources."""

from __future__ import annotations

from pathlib import Path

APP_ROOT = Path(__file__).resolve().parent.parent
SOUNDS_DIR = APP_ROOT / "sounds"
ASSETS_DIR = APP_ROOT / "assets"
APP_ID = "io.github.keytock.KeyTock"
APP_NAME = "KeyTock"
VERSION = "1.1.1"

# One monochrome icon family is used everywhere: tray, application menu,
# window, hero header and notifications. The muted variant replaces the sound
# waves with a slash for the paused tray state.
ICON_SVG = ASSETS_DIR / "keytock-mono.svg"
ICON_256 = ASSETS_DIR / "keytock-mono-256.png"
ICON_128 = ASSETS_DIR / "keytock-mono-128.png"
ICON_64 = ASSETS_DIR / "keytock-mono-64.png"
ICON_32 = ASSETS_DIR / "keytock-mono-32.png"
ICON_24 = ASSETS_DIR / "keytock-mono-24.png"

ICON_MUTED_SVG = ASSETS_DIR / "keytock-mono-muted.svg"
ICON_MUTED_256 = ASSETS_DIR / "keytock-mono-muted-256.png"
ICON_MUTED_128 = ASSETS_DIR / "keytock-mono-muted-128.png"
ICON_MUTED_64 = ASSETS_DIR / "keytock-mono-muted-64.png"
ICON_MUTED_32 = ASSETS_DIR / "keytock-mono-muted-32.png"
ICON_MUTED_24 = ASSETS_DIR / "keytock-mono-muted-24.png"
