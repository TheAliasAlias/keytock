import json
import tempfile
import unittest
from pathlib import Path

from keytock.config import (
    ConfigStore,
    DEFAULT_PRESET,
    DEFAULT_VOLUMES,
    PRESET_LABELS,
    Settings,
    SoundRefError,
    builtin_ref,
    default_sounds,
    parse_builtin_ref,
    resolve_sound_ref,
    sound_label,
)
from keytock.keys import KINDS


class SettingsTests(unittest.TestCase):
    def test_defaults(self):
        settings = Settings()
        self.assertTrue(settings.enabled)
        self.assertEqual(settings.master_volume, 80)
        self.assertEqual(settings.pitch_range, 1.2)
        self.assertEqual(settings.volumes, DEFAULT_VOLUMES)
        self.assertEqual(settings.sounds, default_sounds())
        self.assertEqual(settings.sounds["space"], "builtin:mechanical/space")
        self.assertFalse(settings.autostart)

    def test_round_trip(self):
        original = Settings(
            enabled=False,
            master_volume=63,
            pitch_range=2.4,
            volumes={"normal": 11, "enter": 22, "space": 33, "escape": 44},
            sounds={
                "normal": "builtin:soft/normal",
                "enter": "/tmp/enter.ogg",
                "space": "/tmp/space with spaces.wav",
                "escape": "builtin:typewriter/escape",
            },
            autostart=True,
        )
        restored = Settings.from_dict(json.loads(json.dumps(original.to_dict())))
        self.assertEqual(restored, original)

    def test_untrusted_json_is_clamped_or_defaulted(self):
        settings = Settings.from_dict({
            "enabled": "yes",
            "master_volume": 999,
            "pitch_range": -4,
            "volumes": {"normal": -5, "enter": 150, "space": "loud", "escape": True},
            "sounds": {
                "normal": "builtin:nope/normal",
                "enter": "builtin:mechanical/space",
                "space": "/tmp/my space.wav",
                "escape": 42,
            },
            "autostart": 1,
        })
        self.assertTrue(settings.enabled)  # fallback to default, not truthiness
        self.assertEqual(settings.master_volume, 100)
        self.assertEqual(settings.pitch_range, 0.0)
        self.assertEqual(settings.volumes, {"normal": 0, "enter": 100, "space": 90, "escape": 85})
        self.assertEqual(settings.sounds["normal"], "builtin:mechanical/normal")
        self.assertEqual(settings.sounds["enter"], "builtin:mechanical/enter")
        self.assertEqual(settings.sounds["space"], "/tmp/my space.wav")
        self.assertEqual(settings.sounds["escape"], "builtin:mechanical/escape")
        self.assertFalse(settings.autostart)

    def test_float_and_nan_handling(self):
        settings = Settings.from_dict({
            "master_volume": 49.6,
            "pitch_range": 8.0,
            "volumes": {"normal": float("nan")},
            "sounds": None,
            "enabled": None,
        })
        self.assertEqual(settings.master_volume, 50)
        self.assertEqual(settings.pitch_range, 6.0)
        self.assertEqual(settings.volumes["normal"], 80)
        self.assertEqual(settings.sounds, default_sounds())
        self.assertTrue(settings.enabled)

        not_a_dict = Settings.from_dict(["enabled", True])
        self.assertEqual(not_a_dict, Settings())

    def test_pitch_rounds_to_tenth(self):
        settings = Settings.from_dict({"pitch_range": 1.26})
        self.assertEqual(settings.pitch_range, 1.3)


class SoundReferenceTests(unittest.TestCase):
    def test_builtin_refs(self):
        ref = builtin_ref("typewriter", "enter")
        self.assertEqual(ref, "builtin:typewriter/enter")
        self.assertEqual(parse_builtin_ref(ref), ("typewriter", "enter"))
        self.assertIsNone(parse_builtin_ref("builtin:unknown/enter"))
        self.assertIsNone(parse_builtin_ref("builtin:mechanical/unknown"))
        self.assertIsNone(parse_builtin_ref("/tmp/file.wav"))
        self.assertEqual(sound_label(ref), "Typewriter")
        self.assertEqual(sound_label("/tmp/My Click.ogg"), "My Click.ogg")

    def test_builtin_ref_validation(self):
        with self.assertRaises(SoundRefError):
            builtin_ref("nope", "normal")
        with self.assertRaises(SoundRefError):
            builtin_ref("mechanical", "thumb")

    def test_every_builtin_sound_exists(self):
        with tempfile.TemporaryDirectory() as tmp:
            sounds_dir = Path(tmp)
            for preset in PRESET_LABELS:
                for kind in KINDS:
                    path = resolve_sound_ref(builtin_ref(preset, kind), kind, sounds_dir=sounds_dir)
                    self.assertEqual(path, sounds_dir / preset / f"{kind}.wav")
        # And the real bundled files are present too.
        for preset in PRESET_LABELS:
            for kind in KINDS:
                path = resolve_sound_ref(builtin_ref(preset, kind), kind)
                self.assertTrue(path.is_file(), path)

    def test_mismatched_builtin_kind_rejected(self):
        with self.assertRaises(SoundRefError):
            resolve_sound_ref("builtin:mechanical/space", "enter")

    def test_custom_reference(self):
        path = resolve_sound_ref("/tmp/click.wav")
        self.assertEqual(path, Path("/tmp/click.wav"))
        with self.assertRaises(SoundRefError):
            resolve_sound_ref("   ")


class ConfigStoreTests(unittest.TestCase):
    def test_missing_and_corrupt_files_return_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "nested" / "settings.json"
            store = ConfigStore(path)
            self.assertEqual(store.load(), Settings())
            path.parent.mkdir(parents=True)
            path.write_text("{not json", encoding="utf-8")
            self.assertEqual(store.load(), Settings())
            path.write_text("[1, 2, 3]", encoding="utf-8")
            self.assertEqual(store.load(), Settings())

    def test_save_creates_parent_and_is_atomic(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "a" / "b" / "settings.json"
            store = ConfigStore(path)
            settings = Settings(master_volume=42, pitch_range=0.0)
            store.save(settings)
            self.assertTrue(path.is_file())
            self.assertFalse(path.with_name(path.name + ".tmp").exists())
            self.assertTrue(path.read_text(encoding="utf-8").endswith("\n"))
            loaded = ConfigStore(path).load()
            self.assertEqual(loaded.master_volume, 42)
            self.assertEqual(loaded.pitch_range, 0.0)

    def test_default_config_path_respects_xdg(self):
        import os
        from unittest import mock

        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": "/tmp/xdg-test"}):
            store = ConfigStore()
            self.assertEqual(store.path, Path("/tmp/xdg-test/keytock/settings.json"))


if __name__ == "__main__":
    unittest.main()
