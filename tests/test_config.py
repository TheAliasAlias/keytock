import json
import tempfile
import unittest
from pathlib import Path

from keytock.config import (
    ConfigStore,
    DEFAULT_PRESET,
    DEFAULT_VOLUMES,
    MAX_SAVED_CUSTOM_SOUNDS,
    PRESET_LABELS,
    Settings,
    SoundRefError,
    builtin_ref,
    custom_path_key,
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
        self.assertEqual(settings.custom_sounds, [])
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
            custom_sounds=["/tmp/space with spaces.wav", "/tmp/enter.ogg", "/tmp/click.wav"],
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

    def test_custom_sound_memory_round_trip(self):
        settings = Settings(custom_sounds=["/tmp/a.wav", "/tmp/b.ogg"])
        restored = Settings.from_dict(settings.to_dict())
        self.assertEqual(restored.custom_sounds, ["/tmp/a.wav", "/tmp/b.ogg"])

    def test_custom_sound_list_is_sanitized_and_capped(self):
        items = ["/tmp/a.wav", "", "builtin:mechanical/normal", 42, " /tmp/b.ogg ",
                 "/tmp/../tmp/a.wav", "~/click.wav"]
        items += [f"/tmp/sound{i}.wav" for i in range(20)]
        settings = Settings.from_dict({"custom_sounds": items})
        self.assertEqual(settings.custom_sounds[:3], ["/tmp/a.wav", "/tmp/b.ogg", "~/click.wav"])
        self.assertEqual(len(settings.custom_sounds), MAX_SAVED_CUSTOM_SOUNDS)
        # Relative spelling of the same path is treated as a duplicate.
        dupes = Settings.from_dict({
            "custom_sounds": ["/tmp/click.wav", "/tmp/./click.wav", "~/click.wav", "~/./click.wav"],
        })
        self.assertEqual(dupes.custom_sounds, ["/tmp/click.wav", "~/click.wav"])
        self.assertEqual(Settings.from_dict({"custom_sounds": "nope"}).custom_sounds, [])
        self.assertEqual(Settings.from_dict({"custom_sounds": None}).custom_sounds, [])

    def test_current_custom_selections_are_automatically_remembered(self):
        settings = Settings.from_dict({
            "sounds": {
                "normal": "/tmp/one.wav",
                "enter": "builtin:mechanical/enter",
                "space": "/tmp/two.ogg",
                "escape": "builtin:soft/escape",
            },
            "custom_sounds": [],
        })
        self.assertEqual(settings.custom_sounds, ["/tmp/one.wav", "/tmp/two.ogg"])

        # Even when the saved list is full, current custom selections are kept.
        full = [f"/tmp/old{i}.wav" for i in range(MAX_SAVED_CUSTOM_SOUNDS)]
        settings = Settings.from_dict({
            "sounds": {"normal": "/tmp/current.wav", "space": "/tmp/old0.wav"},
            "custom_sounds": full,
        })
        self.assertEqual(len(settings.custom_sounds), MAX_SAVED_CUSTOM_SOUNDS)
        self.assertIn("/tmp/current.wav", settings.custom_sounds)
        self.assertEqual(settings.custom_sounds[0], "/tmp/current.wav")

    def test_remember_custom_sound_uses_most_recent_order(self):
        settings = Settings()
        settings.remember_custom_sound("builtin:mechanical/normal")
        settings.remember_custom_sound("")
        self.assertEqual(settings.custom_sounds, [])
        settings.remember_custom_sound("/tmp/a.wav")
        settings.remember_custom_sound("/tmp/b.wav")
        settings.remember_custom_sound("/tmp/./a.wav")
        self.assertEqual(settings.custom_sounds, ["/tmp/./a.wav", "/tmp/b.wav"])
        self.assertEqual(custom_path_key("~/x.wav"), str(Path.home() / "x.wav"))
        for i in range(MAX_SAVED_CUSTOM_SOUNDS + 5):
            settings.remember_custom_sound(f"/tmp/many{i}.wav")
        self.assertEqual(len(settings.custom_sounds), MAX_SAVED_CUSTOM_SOUNDS)
        self.assertEqual(settings.custom_sounds[0], f"/tmp/many{MAX_SAVED_CUSTOM_SOUNDS + 4}.wav")
        self.assertNotIn("/tmp/a.wav", settings.custom_sounds)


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
