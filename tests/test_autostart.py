import tempfile
import unittest
from pathlib import Path

from keytock.autostart import (
    AUTOSTART_FILENAME,
    build_desktop_entry,
    is_autostart_enabled,
    quote_exec_arg,
    set_autostart,
)


class AutostartTests(unittest.TestCase):
    def test_quote_exec_arg(self):
        self.assertEqual(quote_exec_arg("/usr/bin/python3"), "/usr/bin/python3")
        self.assertEqual(quote_exec_arg("/home/me/My App/keytock"), '"/home/me/My App/keytock"')
        self.assertEqual(quote_exec_arg("a$b"), '"a\\$b"')
        self.assertEqual(quote_exec_arg('a"b'), '"a\\"b"')
        self.assertEqual(quote_exec_arg("a`b"), '"a\\`b"')
        self.assertEqual(quote_exec_arg("a\\b"), '"a\\\\b"')
        self.assertEqual(quote_exec_arg("100%"), "100%%")
        self.assertEqual(quote_exec_arg("two  spaces"), '"two  spaces"')

    def test_desktop_entry_contents(self):
        entry = build_desktop_entry(["/opt/Key Tock/bin/keytock"])
        self.assertIn("[Desktop Entry]", entry)
        self.assertIn("Type=Application", entry)
        self.assertIn("Name=KeyTock", entry)
        self.assertIn('Exec="/opt/Key Tock/bin/keytock" --minimized', entry)
        self.assertIn("Icon=keytock-mono", entry)
        self.assertIn("X-GNOME-Autostart-enabled=true", entry)
        self.assertTrue(entry.endswith("\n"))

    def test_enable_disable_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "autostart" / AUTOSTART_FILENAME
            self.assertFalse(is_autostart_enabled(target))
            returned = set_autostart(True, path=target, command=["/usr/bin/keytock"])
            self.assertEqual(returned, target)
            self.assertTrue(is_autostart_enabled(target))
            self.assertIn("Exec=/usr/bin/keytock --minimized", target.read_text(encoding="utf-8"))
            set_autostart(False, path=target)
            self.assertFalse(is_autostart_enabled(target))
            # Disabling twice is harmless.
            set_autostart(False, path=target)
            self.assertFalse(target.exists())


if __name__ == "__main__":
    unittest.main()
