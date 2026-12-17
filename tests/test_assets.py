import math
import struct
import unittest
import wave

from keytock.config import PRESET_LABELS, builtin_ref, resolve_sound_ref
from keytock.keys import KINDS
from keytock.resources import (
    ASSETS_DIR,
    ICON_24,
    ICON_64,
    ICON_128,
    ICON_256,
    ICON_MUTED_24,
    ICON_MUTED_64,
    ICON_MUTED_128,
    ICON_MUTED_256,
    ICON_MUTED_SVG,
    ICON_SVG,
    SOUNDS_DIR,
)


class BuiltinAssetTests(unittest.TestCase):
    def test_sound_presets_match_directories(self):
        directories = {p.name for p in SOUNDS_DIR.iterdir() if p.is_dir()}
        self.assertEqual(directories, set(PRESET_LABELS))

    def test_every_builtin_sound_is_valid_and_distinct(self):
        peaks = {}
        for preset in PRESET_LABELS:
            for kind in KINDS:
                path = resolve_sound_ref(builtin_ref(preset, kind), kind)
                self.assertTrue(path.is_file(), path)
                with wave.open(str(path), "rb") as handle:
                    self.assertEqual(handle.getframerate(), 44100)
                    self.assertEqual(handle.getnchannels(), 1)
                    self.assertEqual(handle.getsampwidth(), 2)
                    frames = handle.getnframes()
                    raw = handle.readframes(frames)
                values = struct.unpack(f"<{frames}h", raw)
                duration_ms = frames / 44100 * 1000
                self.assertGreater(duration_ms, 50, path)
                self.assertLess(duration_ms, 400, path)
                peak = max(abs(v) for v in values) / 32767
                rms = math.sqrt(sum(v * v for v in values) / frames) / 32767
                self.assertGreater(peak, 0.3, path)
                self.assertLessEqual(peak, 0.95, path)
                self.assertGreater(rms, 0.03, path)
                # A sound that is silent for most of its span is probably broken.
                loud = sum(1 for v in values if abs(v) > 300)
                self.assertGreater(loud / frames, 0.2, path)
                peaks[(preset, kind)] = (round(peak, 2), round(rms, 3))
        # The four kinds and the three presets should not be identical files.
        self.assertGreater(len(set(peaks.values())), 6)

    def test_icons_are_packaged(self):
        for icon in (ICON_SVG, ICON_24, ICON_64, ICON_128, ICON_256,
                     ICON_MUTED_SVG, ICON_MUTED_24, ICON_MUTED_64,
                     ICON_MUTED_128, ICON_MUTED_256):
            self.assertTrue(icon.is_file(), icon)
            self.assertGreater(icon.stat().st_size, 300, icon)
        self.assertIn("<svg", ICON_SVG.read_text(encoding="utf-8"))
        self.assertIn("<svg", ICON_MUTED_SVG.read_text(encoding="utf-8"))
        # The single app/tray icon family is monochrome; the legacy coloured and
        # symbolic-only artwork should not linger in the asset directory.
        self.assertEqual(ICON_SVG.name, "keytock-mono.svg")
        self.assertEqual(ICON_MUTED_SVG.name, "keytock-mono-muted.svg")
        self.assertFalse(any(ASSETS_DIR.glob("keytock-symbolic*")))
        self.assertFalse((ASSETS_DIR / "keytock.svg").exists())
        self.assertFalse((ASSETS_DIR / "keytock-muted.svg").exists())


if __name__ == "__main__":
    unittest.main()
