"""Key classification shared by the input backends.

Only the *kind* of key matters to KeyTock: normal, enter, space or escape.
Key codes are classified in memory and never logged or persisted.
"""

from __future__ import annotations

KINDS: tuple[str, ...] = ("normal", "enter", "space", "escape")

KIND_LABELS = {
    "normal": "Regular keys",
    "enter": "Enter",
    "space": "Space",
    "escape": "Escape",
}

KIND_DESCRIPTIONS = {
    "normal": "Everything else on the keyboard",
    "enter": "Enter and numpad Enter",
    "space": "The space bar",
    "escape": "The Escape key",
}

# Compact keycap glyph shown beside each row in the settings window.
KIND_GLYPHS = {
    "normal": "A",
    "enter": "↵",
    "space": "␣",
    "escape": "Esc",
}

# Linux evdev key codes (linux/input-event-codes.h).
EVDEV_KEY_ESC = 1
EVDEV_KEY_ENTER = 28
EVDEV_KEY_SPACE = 57
EVDEV_KEY_KPENTER = 96
EVDEV_BTN_MISC = 0x100
EVDEV_BTN_MOUSE = 0x110

# X11 keysyms (X11/keysymdef.h).
XK_SPACE = 0x20
XK_RETURN = 0xFF0D
XK_ESCAPE = 0xFF1B
XK_KP_ENTER = 0xFF8D


def classify_evdev_code(code: int) -> str | None:
    """Map an evdev key code to a sound kind, or ``None`` if it is not a key.

    Mouse buttons and other non-keyboard event codes begin at 0x100 and are
    deliberately ignored, so clicks never trigger keyboard sounds.
    """
    if not isinstance(code, int):
        return None
    if code == EVDEV_KEY_ESC:
        return "escape"
    if code in (EVDEV_KEY_ENTER, EVDEV_KEY_KPENTER):
        return "enter"
    if code == EVDEV_KEY_SPACE:
        return "space"
    if 1 <= code < EVDEV_BTN_MISC:
        return "normal"
    return None


def classify_keysym(keysym: int | None) -> str | None:
    """Map an X11 keysym to a sound kind, or ``None`` for an unmapped key."""
    if not isinstance(keysym, int) or keysym <= 0:
        return None
    if keysym == XK_ESCAPE:
        return "escape"
    if keysym in (XK_RETURN, XK_KP_ENTER):
        return "enter"
    if keysym == XK_SPACE:
        return "space"
    return "normal"
