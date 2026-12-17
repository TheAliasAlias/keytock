"""Global keyboard listeners for Wayland (evdev) and X11 (XRecord).

Wayland does not let ordinary applications observe keys typed into other
windows.  On Linux the standard solution is to read the kernel's input events
directly from ``/dev/input/event*``, which requires membership in the ``input``
group (or equivalent permissions).  On X11 sessions KeyTock falls back to the
X RECORD extension, which needs no extra group.

Both backends classify each physical key press and immediately discard the key
code.  Nothing typed is logged, buffered or sent anywhere.  Key releases and
auto-repeat events (evdev value 2) are ignored so a held key does not rattle.
"""

from __future__ import annotations

import logging
import os
import selectors
import struct
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .keys import classify_evdev_code, classify_keysym

logger = logging.getLogger(__name__)

EV_KEY = 1
EV_REL = 2
INPUT_EVENT = struct.Struct("llHHi")
INPUT_EVENT_SIZE = INPUT_EVENT.size

# Linux input event codes needed to recognise a keyboard via sysfs.
EV_KEY_BIT = 1
KEY_A = 30
KEY_SPACE = 57


@dataclass(frozen=True)
class BackendStatus:
    backend: str
    state: str  # starting | listening | permission_denied | unavailable | stopped
    devices: tuple[str, ...] = ()
    message: str = ""


@dataclass(frozen=True)
class DeviceInfo:
    path: Path
    name: str
    sys_name: str


# ---------------------------------------------------------------------------
# Pure helpers (unit-tested without touching real devices)
# ---------------------------------------------------------------------------

def _bitmask_tokens(text: str) -> list[int]:
    tokens: list[int] = []
    for token in text.split():
        try:
            tokens.append(int(token, 16))
        except ValueError:
            return []
    return tokens


def bit_is_set(tokens: list[int], bit: int) -> bool:
    """Test a bit in a sysfs capability bitmap (most-significant word first)."""
    if bit < 0:
        return False
    word_index, offset = divmod(bit, 64)
    index = len(tokens) - 1 - word_index
    if index < 0 or index >= len(tokens):
        return False
    return bool(tokens[index] & (1 << offset))


def capabilities_look_like_keyboard(capabilities_dir: Path) -> bool:
    """True when EV_KEY, KEY_A and KEY_SPACE are advertised by the device."""
    try:
        ev_tokens = _bitmask_tokens((capabilities_dir / "ev").read_text(encoding="ascii").strip())
        key_tokens = _bitmask_tokens((capabilities_dir / "key").read_text(encoding="ascii").strip())
    except OSError:
        return False
    if not bit_is_set(ev_tokens, EV_KEY_BIT):
        return False
    return bit_is_set(key_tokens, KEY_A) and bit_is_set(key_tokens, KEY_SPACE)


def _sys_name_key(name: str) -> tuple[int, str]:
    suffix = name[5:] if name.startswith("event") else ""
    if suffix.isdigit():
        return int(suffix), name
    return 1_000_000, name


def discover_keyboards(
    input_root: Path | str = "/dev/input",
    sysfs_root: Path | str = "/sys/class/input",
) -> list[DeviceInfo]:
    """Find keyboard event devices in sysfs without opening any device node."""
    input_dir = Path(input_root)
    sys_dir = Path(sysfs_root)
    try:
        entries = sorted(sys_dir.glob("event*"), key=lambda p: _sys_name_key(p.name))
    except OSError:
        return []

    keyboards: list[DeviceInfo] = []
    for entry in entries:
        device_dir = entry / "device"
        if not capabilities_look_like_keyboard(device_dir / "capabilities"):
            continue
        try:
            name = (device_dir / "name").read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            name = entry.name
        keyboards.append(DeviceInfo(path=input_dir / entry.name, name=name or entry.name,
                                    sys_name=entry.name))
    return keyboards


def parse_input_events(buffer: bytes) -> tuple[list[tuple[int, int, int]], bytes]:
    """Unpack complete ``struct input_event`` records, returning leftover bytes."""
    count = len(buffer) // INPUT_EVENT_SIZE
    events: list[tuple[int, int, int]] = []
    for index in range(count):
        _sec, _usec, event_type, code, value = INPUT_EVENT.unpack_from(
            buffer, index * INPUT_EVENT_SIZE
        )
        events.append((event_type, code, value))
    return events, buffer[count * INPUT_EVENT_SIZE:]


def kind_for_input_event(event_type: int, code: int, value: int) -> str | None:
    """Return a sound kind for a physical key-down event, else ``None``."""
    if event_type != EV_KEY or value != 1:
        return None
    return classify_evdev_code(code)


def _safe_call(callback: Callable | None, *args) -> None:
    if callback is None:
        return
    try:
        callback(*args)
    except Exception:  # keep the listener alive even if a UI callback misbehaves
        logger.exception("Keyboard backend callback failed")


# ---------------------------------------------------------------------------
# evdev backend
# ---------------------------------------------------------------------------

@dataclass
class _OpenDevice:
    device: DeviceInfo
    buffer: bytes = b""


class EvdevBackend:
    """Reads keyboard events straight from ``/dev/input/event*``.

    The backend never grabs or writes to a device, so typing, shortcuts and
    other applications are completely unaffected.  It rescans periodically to
    pick up keyboards plugged in after startup.
    """

    backend_name = "evdev"

    def __init__(self, on_key: Callable[[str], None], on_status: Callable[[BackendStatus], None] | None = None, *,
                 input_root: Path | str = "/dev/input",
                 sysfs_root: Path | str = "/sys/class/input",
                 poll_interval: float = 1.0) -> None:
        self._on_key = on_key
        self._on_status = on_status
        self._input_root = Path(input_root)
        self._sysfs_root = Path(sysfs_root)
        self._poll_interval = max(0.05, float(poll_interval))
        self._selector: selectors.BaseSelector | None = None
        self._open: dict[int, _OpenDevice] = {}
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._status_lock = threading.Lock()
        self._status = BackendStatus(self.backend_name, "starting")

    # -- lifecycle ----------------------------------------------------------

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, name="keytock-evdev", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop_event.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)

    @property
    def status(self) -> BackendStatus:
        with self._status_lock:
            return self._status

    # -- internals ----------------------------------------------------------

    def _set_status(self, status: BackendStatus) -> None:
        with self._status_lock:
            if status == self._status:
                return
            self._status = status
        _safe_call(self._on_status, status)

    def _close_fd(self, fd: int) -> None:
        state = self._open.pop(fd, None)
        selector = self._selector
        if selector is not None:
            try:
                selector.unregister(fd)
            except Exception:
                pass
        try:
            os.close(fd)
        except OSError:
            pass
        if state is not None:
            logger.info("Keyboard device removed: %s", state.device.name)

    def _open_new_devices(self) -> None:
        selector = self._selector
        if selector is None:
            return
        discovered = discover_keyboards(self._input_root, self._sysfs_root)
        open_paths = {state.device.path for state in self._open.values()}
        for device in discovered:
            if device.path in open_paths:
                continue
            try:
                fd = os.open(device.path, os.O_RDONLY | os.O_NONBLOCK)
            except OSError:
                continue
            try:
                selector.register(fd, selectors.EVENT_READ, _OpenDevice(device=device))
            except Exception:
                try:
                    os.close(fd)
                except OSError:
                    pass
                continue
            self._open[fd] = _OpenDevice(device=device)
            open_paths.add(device.path)
            logger.info("Listening to keyboard device: %s", device.name)

        if self._open:
            names = tuple(sorted(state.device.name for state in self._open.values()))
            self._set_status(BackendStatus(
                self.backend_name, "listening", names,
                "Listening for keyboard events through /dev/input.",
            ))
        elif discovered:
            names = tuple(sorted(device.name for device in discovered))
            self._set_status(BackendStatus(
                self.backend_name, "permission_denied", names,
                "Keyboard devices were found but could not be opened. "
                "Membership in the input group is required on Wayland.",
            ))
        else:
            self._set_status(BackendStatus(
                self.backend_name, "unavailable", (),
                "No keyboard input devices were found.",
            ))

    def _drain(self, fd: int) -> None:
        state = self._open.get(fd)
        if state is None:
            return
        try:
            while True:
                chunk = os.read(fd, 4096)
                if not chunk:
                    self._close_fd(fd)
                    self._open_new_devices()
                    return
                state.buffer += chunk
                events, state.buffer = parse_input_events(state.buffer)
                for event_type, code, value in events:
                    kind = kind_for_input_event(event_type, code, value)
                    if kind is not None:
                        _safe_call(self._on_key, kind)
        except BlockingIOError:
            return
        except OSError:
            self._close_fd(fd)
            self._open_new_devices()

    def _run(self) -> None:
        selector = selectors.DefaultSelector()
        self._selector = selector
        last_scan = 0.0
        timeout_slice = min(0.25, self._poll_interval)
        try:
            while not self._stop_event.is_set():
                now = time.monotonic()
                if now - last_scan >= self._poll_interval:
                    self._open_new_devices()
                    last_scan = now
                if not self._open:
                    self._stop_event.wait(timeout_slice)
                    continue
                try:
                    ready = selector.select(timeout=timeout_slice)
                except OSError:
                    ready = []
                for key, _mask in ready:
                    self._drain(key.fd)
        finally:
            for fd in list(self._open):
                self._close_fd(fd)
            self._selector = None
            try:
                selector.close()
            except Exception:
                pass
            self._set_status(BackendStatus(self.backend_name, "stopped"))


# ---------------------------------------------------------------------------
# X11 backend
# ---------------------------------------------------------------------------

class X11Backend:
    """Listens through the X RECORD extension; no extra group needed on X11."""

    backend_name = "x11"
    _RANGES = [{
        "core_requests": (0, 0),
        "core_replies": (0, 0),
        "ext_requests": (0, 0, 0, 0),
        "ext_replies": (0, 0, 0, 0),
        "delivered_events": (0, 0),
        "device_events": (2, 3),  # KeyPress, KeyRelease
        "errors": (0, 0),
        "client_started": False,
        "client_died": False,
    }]

    def __init__(self, on_key: Callable[[str], None],
                 on_status: Callable[[BackendStatus], None] | None = None) -> None:
        self._on_key = on_key
        self._on_status = on_status
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._status_lock = threading.Lock()
        self._status = BackendStatus(self.backend_name, "starting")
        self._context = None

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run, name="keytock-x11", daemon=True)
        self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        self._stop_event.set()
        context = self._context
        if context is not None:
            try:
                from Xlib import display
                from Xlib.ext import record

                control = display.Display()
                try:
                    record.disable_context(control, context)
                    control.sync()
                finally:
                    control.close()
            except Exception:
                pass
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)

    @property
    def status(self) -> BackendStatus:
        with self._status_lock:
            return self._status

    def _set_status(self, status: BackendStatus) -> None:
        with self._status_lock:
            if status == self._status:
                return
            self._status = status
        _safe_call(self._on_status, status)

    def _run(self) -> None:
        try:
            from Xlib import X, display
            from Xlib.ext import record
            from Xlib.protocol import rq
        except Exception as exc:
            self._set_status(BackendStatus(
                self.backend_name, "unavailable", (),
                f"python3-xlib is required for X11 keyboard capture ({exc}).",
            ))
            return

        local = None
        control = None
        context = None
        announced_listening = False
        try:
            local = display.Display()
            control = display.Display()
            if not local.query_extension("RECORD").present:
                self._set_status(BackendStatus(
                    self.backend_name, "unavailable", (),
                    "This X server does not provide the RECORD extension.",
                ))
                return

            def callback(reply) -> None:
                if reply.category in (record.StartOfData, record.EndOfData):
                    return
                data = reply.data
                while data:
                    event, data = rq.EventField(None).parse_binary_value(
                        data, local.display, None, None
                    )
                    if event.type == X.KeyPress:
                        keysym = local.keycode_to_keysym(event.detail, 0)
                        kind = classify_keysym(keysym)
                        if kind is not None:
                            _safe_call(self._on_key, kind)

            context = record.create_context(control, 0, [record.AllClients], self._RANGES)
            self._context = context
            control.sync()
            if self._stop_event.is_set():
                return
            announced_listening = True
            self._set_status(BackendStatus(
                self.backend_name, "listening", (),
                "Listening for keyboard events through the X RECORD extension.",
            ))
            record.enable_context(control, context, callback)
        except Exception as exc:
            if not self._stop_event.is_set():
                self._set_status(BackendStatus(
                    self.backend_name, "unavailable", (),
                    f"X11 keyboard capture could not start ({exc}).",
                ))
        finally:
            self._context = None
            if context is not None and control is not None:
                try:
                    record.free_context(control, context)
                    control.sync()
                except Exception:
                    pass
            for connection in (control, local):
                if connection is not None:
                    try:
                        connection.close()
                    except Exception:
                        pass
            if announced_listening:
                self._set_status(BackendStatus(self.backend_name, "stopped"))
