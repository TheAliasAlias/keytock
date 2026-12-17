#!/usr/bin/env python3
"""Rasterize assets/keytock.svg into the PNG sizes used by the tray and installer."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
SIZES = (24, 32, 48, 64, 128, 256)
ICONS = (
    "keytock",
    "keytock-muted",
    "keytock-symbolic",
    "keytock-muted-symbolic",
)


def main() -> int:
    try:
        import gi

        gi.require_version("GdkPixbuf", "2.0")
        from gi.repository import GdkPixbuf
    except (ImportError, ValueError) as exc:
        print(f"GdkPixbuf is required to rasterize the icon: {exc}", file=sys.stderr)
        return 1

    for name in ICONS:
        svg = ASSETS / f"{name}.svg"
        for size in SIZES:
            pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_size(str(svg), size, size)
            out = ASSETS / f"{name}-{size}.png"
            pixbuf.savev(str(out), "png", [], [])
            print(f"wrote {out.relative_to(ROOT)} ({size}x{size})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
