import unittest
from types import SimpleNamespace

from keytock.app import KeyTockController, PlaybackParams
from keytock.backends import BackendStatus
from keytock.config import Settings
from keytock.keys import KINDS


class FakeEngine:
    def __init__(self, error=None):
        self.last_error = error
        self.calls = []

    def submit(self, samples, gain=1.0, pitch_factor=1.0):
        self.calls.append((samples, gain, pitch_factor))
        return True


def bare_controller(*, enabled=True, error=None, status=None):
    """A controller with only the attributes needed for pure playback/banner logic."""
    controller = object.__new__(KeyTockController)
    controller._quitting = False
    controller.engine = FakeEngine(error)
    controller.settings = Settings(enabled=enabled)
    controller._backend_status = status or BackendStatus("evdev", "listening", ("Keyboard",))
    controller._samples = {kind: f"samples-{kind}" for kind in KINDS}
    controller._playback = PlaybackParams(
        enabled=enabled,
        master=controller.settings.master_volume,
        volumes=dict(controller.settings.volumes),
        pitch_range=0.0,  # deterministic pitch factor 1.0 for assertions
    )
    return controller


class PlaybackLogicTests(unittest.TestCase):
    def test_on_key_uses_kind_volume_and_master(self):
        c = bare_controller()
        c._on_key("space")
        self.assertEqual(len(c.engine.calls), 1)
        samples, gain, factor = c.engine.calls[0]
        self.assertEqual(samples, "samples-space")
        self.assertAlmostEqual(gain, 0.80 * 0.90)
        self.assertEqual(factor, 1.0)

    def test_on_key_respects_pause_and_zero_volume(self):
        c = bare_controller(enabled=False)
        c._on_key("normal")
        self.assertEqual(c.engine.calls, [])

        c = bare_controller()
        c._playback = PlaybackParams(True, 80, {**c.settings.volumes, "escape": 0}, 0.0)
        c._on_key("escape")
        self.assertEqual(c.engine.calls, [])
        c._on_key("enter")
        self.assertEqual(len(c.engine.calls), 1)

    def test_preview_ignores_pause_but_uses_current_volumes(self):
        c = bare_controller(enabled=False)
        c.settings.master_volume = 50
        c.settings.volumes["enter"] = 40
        c.settings.pitch_range = 0.0
        c._preview("enter")
        samples, gain, factor = c.engine.calls[0]
        self.assertEqual(samples, "samples-enter")
        self.assertAlmostEqual(gain, 0.20)
        self.assertEqual(factor, 1.0)

    def test_preview_applies_random_pitch_factor(self):
        c = bare_controller()
        c.settings.pitch_range = 3.0
        c._preview("normal")
        factor = c.engine.calls[0][2]
        self.assertGreaterEqual(factor, 2 ** (-3 / 12))
        self.assertLessEqual(factor, 2 ** (3 / 12))


class BannerModelTests(unittest.TestCase):
    def test_permission_banner_is_first_priority(self):
        c = bare_controller(
            enabled=False,
            status=BackendStatus("evdev", "permission_denied", ("Keyboard",)),
        )
        icon, style, title, detail, is_markup, show_copy = c._banner_model()
        self.assertEqual(icon, "dialog-warning-symbolic")
        self.assertEqual(style, "banner-warn")
        self.assertIn("one-time setup", title)
        self.assertIn("usermod -aG input", detail)
        self.assertTrue(is_markup)
        self.assertTrue(show_copy)

    def test_audio_error_overrides_everything(self):
        c = bare_controller(
            error="connection refused",
            status=BackendStatus("evdev", "permission_denied", ("Keyboard",)),
        )
        icon, style, title, detail, _markup, show_copy = c._banner_model()
        self.assertEqual(style, "banner-error")
        self.assertIn("Audio output", title)
        self.assertEqual(detail, "connection refused")
        self.assertFalse(show_copy)

    def test_paused_banner(self):
        c = bare_controller(enabled=False)
        icon, style, title, detail, _markup, _copy = c._banner_model()
        self.assertEqual(style, "banner-info")
        self.assertEqual(title, "Sounds are paused")
        self.assertIn("switch", detail)

    def test_ready_banner_names_one_or_many_devices(self):
        c = bare_controller(status=BackendStatus("evdev", "listening", ("Keyboard",)))
        _icon, style, title, _detail, _markup, show_copy = c._banner_model()
        self.assertEqual(style, "banner-ready")
        self.assertEqual(title, "Listening to Keyboard")
        self.assertFalse(show_copy)

        c._backend_status = BackendStatus("evdev", "listening", ("Keyboard", "USB Board"))
        self.assertEqual(c._banner_model()[2], "Listening to 2 keyboards")

        c._backend_status = BackendStatus("x11", "listening", ())
        self.assertEqual(c._banner_model()[2], "Listening via X11")

    def test_unavailable_banner_shows_backend_message(self):
        c = bare_controller(status=BackendStatus("evdev", "unavailable", (), "No keyboard input devices were found."))
        _icon, style, title, detail, _markup, _copy = c._banner_model()
        self.assertEqual(style, "banner-warn")
        self.assertEqual(detail, "No keyboard input devices were found.")


if __name__ == "__main__":
    unittest.main()
