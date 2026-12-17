"""Settings model, validation and JSON persistence."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .keys import KINDS
from .resources import SOUNDS_DIR

SETTINGS_VERSION = 1
MIN_PITCH = 0.0
MAX_PITCH = 6.0
MIN_VOLUME = 0
MAX_VOLUME = 100

DEFAULT_PRESET = "mechanical"

PRESET_LABELS = {
    "mechanical": "Mechanical",
    "typewriter": "Typewriter",
    "soft": "Soft laptop",
}

DEFAULT_VOLUMES = {
    "normal": 80,
    "enter": 85,
    "space": 90,
    "escape": 85,
}
DEFAULT_MASTER_VOLUME = 80
DEFAULT_PITCH_RANGE = 1.2

BUILTIN_PREFIX = "builtin:"


class SoundRefError(ValueError):
    """Raised when a sound reference cannot be resolved."""


def builtin_ref(preset: str, kind: str) -> str:
    if preset not in PRESET_LABELS:
        raise SoundRefError(f"Unknown built-in sound pack: {preset!r}")
    if kind not in KINDS:
        raise SoundRefError(f"Unknown key kind: {kind!r}")
    return f"{BUILTIN_PREFIX}{preset}/{kind}"


def parse_builtin_ref(ref: str) -> tuple[str, str] | None:
    """Return ``(preset, kind)`` for a built-in reference, else ``None``."""
    if not isinstance(ref, str) or not ref.startswith(BUILTIN_PREFIX):
        return None
    body = ref[len(BUILTIN_PREFIX):]
    preset, sep, kind = body.partition("/")
    if not sep or preset not in PRESET_LABELS or kind not in KINDS:
        return None
    return preset, kind


def default_sounds(preset: str = DEFAULT_PRESET) -> dict[str, str]:
    return {kind: builtin_ref(preset, kind) for kind in KINDS}


def resolve_sound_ref(ref: str, kind: str | None = None,
                      sounds_dir: Path | None = None) -> Path:
    """Resolve a built-in reference or custom path to a filesystem path."""
    parsed = parse_builtin_ref(ref)
    if parsed is not None:
        preset, ref_kind = parsed
        if kind is not None and ref_kind != kind:
            raise SoundRefError(f"Built-in sound {ref!r} does not match kind {kind!r}")
        return (sounds_dir or SOUNDS_DIR) / preset / f"{ref_kind}.wav"
    if not isinstance(ref, str) or not ref.strip():
        raise SoundRefError("Sound reference is empty")
    return Path(ref).expanduser()


def sound_label(ref: str) -> str:
    """Human-readable label for a sound reference."""
    parsed = parse_builtin_ref(ref)
    if parsed is not None:
        return PRESET_LABELS[parsed[0]]
    name = Path(ref).name
    return name or ref


def _coerce_bool(value: Any, default: bool) -> bool:
    return value if isinstance(value, bool) else default


def _coerce_volume(value: Any, default: int) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    try:
        if value != value:  # NaN
            return default
    except TypeError:
        return default
    return max(MIN_VOLUME, min(MAX_VOLUME, int(round(value))))


def _coerce_pitch(value: Any, default: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    try:
        if value != value:  # NaN
            return default
    except TypeError:
        return default
    clamped = max(MIN_PITCH, min(MAX_PITCH, float(value)))
    return round(clamped, 1)


def _coerce_ref(value: Any, kind: str, default: str) -> str:
    if not isinstance(value, str):
        return default
    ref = value.strip()
    if not ref:
        return default
    if ref.startswith(BUILTIN_PREFIX):
        parsed = parse_builtin_ref(ref)
        if parsed is None or parsed[1] != kind:
            return default
        return ref
    return ref


@dataclass
class Settings:
    enabled: bool = True
    master_volume: int = DEFAULT_MASTER_VOLUME
    pitch_range: float = DEFAULT_PITCH_RANGE
    volumes: dict[str, int] = field(default_factory=lambda: dict(DEFAULT_VOLUMES))
    sounds: dict[str, str] = field(default_factory=lambda: default_sounds())
    autostart: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": SETTINGS_VERSION,
            "enabled": bool(self.enabled),
            "master_volume": int(self.master_volume),
            "pitch_range": float(self.pitch_range),
            "volumes": {kind: int(self.volumes[kind]) for kind in KINDS},
            "sounds": {kind: str(self.sounds[kind]) for kind in KINDS},
            "autostart": bool(self.autostart),
        }

    @classmethod
    def from_dict(cls, data: Any) -> "Settings":
        """Build settings from untrusted JSON, falling back per field."""
        if not isinstance(data, dict):
            return cls()

        volumes_in = data.get("volumes") if isinstance(data.get("volumes"), dict) else {}
        sounds_in = data.get("sounds") if isinstance(data.get("sounds"), dict) else {}
        defaults = cls()

        volumes = {
            kind: _coerce_volume(volumes_in.get(kind), defaults.volumes[kind])
            for kind in KINDS
        }
        sounds = {
            kind: _coerce_ref(sounds_in.get(kind), kind, defaults.sounds[kind])
            for kind in KINDS
        }
        return cls(
            enabled=_coerce_bool(data.get("enabled"), defaults.enabled),
            master_volume=_coerce_volume(data.get("master_volume"), defaults.master_volume),
            pitch_range=_coerce_pitch(data.get("pitch_range"), defaults.pitch_range),
            volumes=volumes,
            sounds=sounds,
            autostart=_coerce_bool(data.get("autostart"), defaults.autostart),
        )


def default_config_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME")
    root = Path(base).expanduser() if base else Path.home() / ".config"
    return root / "keytock" / "settings.json"


class ConfigStore:
    """Load and atomically save ``settings.json``."""

    def __init__(self, path: Path | str | None = None) -> None:
        self.path = Path(path) if path is not None else default_config_path()

    def load(self) -> Settings:
        try:
            with self.path.open("r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            return Settings()
        return Settings.from_dict(data)

    def save(self, settings: Settings) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        payload = json.dumps(settings.to_dict(), indent=2, ensure_ascii=False) + "\n"
        tmp.write_text(payload, encoding="utf-8")
        os.replace(tmp, self.path)
