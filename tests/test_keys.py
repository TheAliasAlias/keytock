import unittest

from keytock.keys import (
    KIND_DESCRIPTIONS,
    KIND_GLYPHS,
    KIND_LABELS,
    KINDS,
    classify_evdev_code,
    classify_keysym,
)


class KeyClassificationTests(unittest.TestCase):
    def test_evdev_special_keys(self):
        self.assertEqual(classify_evdev_code(1), "escape")
        self.assertEqual(classify_evdev_code(28), "enter")
        self.assertEqual(classify_evdev_code(96), "enter")
        self.assertEqual(classify_evdev_code(57), "space")

    def test_evdev_regular_keys(self):
        for code in (30, 48, 42, 14, 59, 103, 224, 255):  # A, B, Shift, Backspace, F1, Up, Meta, max key
            self.assertEqual(classify_evdev_code(code), "normal", code)

    def test_evdev_ignores_non_keyboard_events(self):
        for code in (0, 0x100, 0x110, 0x111, 0x114, 0x200, -1, 999, None, "30"):
            self.assertIsNone(classify_evdev_code(code), code)

    def test_x11_keysyms(self):
        self.assertEqual(classify_keysym(0xFF1B), "escape")
        self.assertEqual(classify_keysym(0xFF0D), "enter")
        self.assertEqual(classify_keysym(0xFF8D), "enter")
        self.assertEqual(classify_keysym(0x20), "space")
        self.assertEqual(classify_keysym(ord("a")), "normal")
        self.assertIsNone(classify_keysym(0))
        self.assertIsNone(classify_keysym(None))

    def test_ui_tables_cover_every_kind(self):
        for kind in KINDS:
            self.assertIn(kind, KIND_LABELS)
            self.assertIn(kind, KIND_DESCRIPTIONS)
            self.assertIn(kind, KIND_GLYPHS)


if __name__ == "__main__":
    unittest.main()
