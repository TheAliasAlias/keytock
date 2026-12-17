"""Start-at-login support using the XDG autostart directory."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from .resources import APP_ROOT

AUTOSTART_FILENAME = "io.github.keytock.KeyTock.desktop"
_SAFE_EXEC_CHARS = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789/._+-=:,@%")


def autostart_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME")
    root = Path(base).expanduser() if base else Path.home() / ".config"
    return root / "autostart"


def autostart_path() -> Path:
    return autostart_dir() / AUTOSTART_FILENAME


def quote_exec_arg(arg: str) -> str:
    """Quote one argument according to the Desktop Entry ``Exec`` rules."""
    arg = str(arg).replace("%", "%%")
    if arg and all(ch in _SAFE_EXEC_CHARS for ch in arg):
        return arg
    escaped = []
    for ch in arg:
        if ch in ('\\', '"', '`', '$'):
            escaped.append("\\" + ch)
        else:
            escaped.append(ch)
    return '"' + "".join(escaped) + '"'


def autostart_command() -> list[str]:
    """Command used when KeyTock is launched at login."""
    override = os.environ.get("KEYTOCK_AUTOSTART_COMMAND")
    if override:
        return [override]
    installed = Path.home() / ".local" / "bin" / "keytock"
    if installed.exists():
        return [str(installed)]
    return [sys.executable, str(APP_ROOT / "bin" / "keytock")]


def build_desktop_entry(command: list[str] | None = None) -> str:
    exec_line = " ".join(quote_exec_arg(part) for part in (command or autostart_command()))
    return "\n".join([
        "[Desktop Entry]",
        "Type=Application",
        "Version=1.0",
        "Name=KeyTock",
        "Comment=Keyboard sounds with per-key volumes and pitch variation",
        f"Exec={exec_line} --minimized",
        "Icon=keytock-mono",
        "Terminal=false",
        "StartupNotify=false",
        "X-GNOME-Autostart-enabled=true",
        "Categories=Utility;",
        "",
    ])


def set_autostart(enabled: bool, *, path: Path | str | None = None,
                  command: list[str] | None = None) -> Path:
    """Enable or disable autostart. Returns the desktop file path."""
    target = Path(path) if path is not None else autostart_path()
    if enabled:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(build_desktop_entry(command), encoding="utf-8")
    else:
        try:
            target.unlink()
        except FileNotFoundError:
            pass
    return target


def is_autostart_enabled(path: Path | str | None = None) -> bool:
    target = Path(path) if path is not None else autostart_path()
    return target.is_file()
