import os
import struct
import tempfile
import threading
import time
import unittest
from pathlib import Path

from keytock.backends import (
    BackendStatus,
    EV_KEY,
    EV_REL,
    EvdevBackend,
    INPUT_EVENT,
    bit_is_set,
    capabilities_look_like_keyboard,
    discover_keyboards,
    kind_for_input_event,
    parse_input_events,
)


REAL_KEYBOARD_KEY_TOKENS = [
    0x402000007,
    0xFF803078F800D001,
    0xFEFFFFDFFFCFFFFF,
    0xFFFFFFFFFFFFFFFE,
]


def wait_until(predicate, timeout=3.0, interval=0.01):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return bool(predicate())


def write_sysfs_device(sysfs_root: Path, event_name: str, *, name: str,
                       ev: str = "120013", key: str | None = None) -> None:
    capabilities = sysfs_root / event_name / "device" / "capabilities"
    capabilities.mkdir(parents=True)
    (capabilities / "ev").write_text(ev, encoding="ascii")
    (capabilities / "key").write_text(
        key if key is not None else "402000007 ff803078f800d001 feffffdfffcfffff fffffffffffffffe",
        encoding="ascii",
    )
    (sysfs_root / event_name / "device" / "name").write_text(name, encoding="utf-8")


class CapabilityTests(unittest.TestCase):
    def test_bit_is_set_across_words(self):
        # sysfs prints the highest 64-bit word first.
        tokens = [0x2, 0x0, 0x0, 0x2]
        self.assertTrue(bit_is_set(tokens, 1))      # lowest word, bit 1
        self.assertFalse(bit_is_set(tokens, 0))
        self.assertFalse(bit_is_set(tokens, 63))
        self.assertTrue(bit_is_set(tokens, 193))    # highest word, bit 1
        self.assertFalse(bit_is_set(tokens, 192))
        self.assertFalse(bit_is_set(tokens, 256))
        self.assertFalse(bit_is_set(tokens, -1))
        self.assertTrue(bit_is_set(REAL_KEYBOARD_KEY_TOKENS, 30))
        self.assertTrue(bit_is_set(REAL_KEYBOARD_KEY_TOKENS, 57))
        self.assertFalse(bit_is_set(REAL_KEYBOARD_KEY_TOKENS, 0))

    def test_capabilities_identify_keyboards(self):
        with tempfile.TemporaryDirectory() as tmp:
            caps = Path(tmp)
            (caps / "ev").write_text("120013", encoding="ascii")
            (caps / "key").write_text("402000007 ff803078f800d001 feffffdfffcfffff fffffffffffffffe",
                                      encoding="ascii")
            self.assertTrue(capabilities_look_like_keyboard(caps))

            # Mouse-like device: EV_KEY set, but no letter keys.
            (caps / "ev").write_text("17", encoding="ascii")
            (caps / "key").write_text("30000 0 0 0 0", encoding="ascii")
            self.assertFalse(capabilities_look_like_keyboard(caps))

            (caps / "ev").write_text("1", encoding="ascii")  # EV_SYN only, no EV_KEY
            (caps / "key").write_text("ffffffffffffffff ffffffffffffffff ffffffffffffffff ffffffffffffffff",
                                      encoding="ascii")
            self.assertFalse(capabilities_look_like_keyboard(caps))

            (caps / "ev").write_text("not-hex", encoding="ascii")
            self.assertFalse(capabilities_look_like_keyboard(caps))
            self.assertFalse(capabilities_look_like_keyboard(Path(tmp) / "missing"))

    def test_discover_keyboards_filters_and_sorts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            input_root = root / "input"
            sysfs = root / "sys"
            write_sysfs_device(sysfs, "event12", name="USB Keyboard")
            write_sysfs_device(sysfs, "event3", name="Laptop Keyboard")
            write_sysfs_device(sysfs, "event4", name="Mouse", ev="17", key="30000 0 0 0 0")
            write_sysfs_device(sysfs, "event5", name="Touchpad", ev="1b", key="0 0 0 0 0")
            # A malformed device directory must simply be ignored.
            (sysfs / "event7" / "device").mkdir(parents=True)

            found = discover_keyboards(input_root, sysfs)
            self.assertEqual([d.name for d in found], ["Laptop Keyboard", "USB Keyboard"])
            self.assertEqual([d.sys_name for d in found], ["event3", "event12"])
            self.assertEqual(found[0].path, input_root / "event3")
            self.assertEqual(discover_keyboards(root / "none", root / "nothing"), [])


class EventParsingTests(unittest.TestCase):
    def test_parse_input_events_handles_partial_records(self):
        first = INPUT_EVENT.pack(1, 2, EV_KEY, 30, 1)
        second = INPUT_EVENT.pack(1, 4, EV_REL, 0, 2)
        events, leftover = parse_input_events(first + second[:5])
        self.assertEqual(events, [(EV_KEY, 30, 1)])
        self.assertEqual(leftover, second[:5])
        completed, leftover2 = parse_input_events(leftover + second[5:])
        self.assertEqual(completed, [(EV_REL, 0, 2)])
        self.assertEqual(leftover2, b"")

    def test_kind_for_input_event(self):
        self.assertEqual(kind_for_input_event(EV_KEY, 30, 1), "normal")
        self.assertEqual(kind_for_input_event(EV_KEY, 57, 1), "space")
        self.assertEqual(kind_for_input_event(EV_KEY, 28, 1), "enter")
        self.assertEqual(kind_for_input_event(EV_KEY, 96, 1), "enter")
        self.assertEqual(kind_for_input_event(EV_KEY, 1, 1), "escape")
        self.assertIsNone(kind_for_input_event(EV_KEY, 30, 0))   # release
        self.assertIsNone(kind_for_input_event(EV_KEY, 30, 2))   # auto-repeat
        self.assertIsNone(kind_for_input_event(EV_REL, 30, 1))   # not a key event
        self.assertIsNone(kind_for_input_event(EV_KEY, 0x110, 1))  # mouse button


class EvdevBackendTests(unittest.TestCase):
    def test_permission_denied_with_fixture_device(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sysfs = root / "sys"
            input_root = root / "input"
            input_root.mkdir()
            touch = input_root / "event3"
            touch.touch()
            os.chmod(touch, 0o000)  # root can still open; normal users get EACCES
            write_sysfs_device(sysfs, "event3", name="Fixture Keyboard")
            if os.geteuid() == 0:
                self.skipTest("root bypasses file permissions")
            statuses = []
            backend = EvdevBackend(
                lambda _kind: None, statuses.append,
                input_root=input_root, sysfs_root=sysfs, poll_interval=0.05,
            )
            backend.start()
            try:
                self.assertTrue(wait_until(lambda: bool(statuses)))
                self.assertEqual(statuses[0].state, "permission_denied")
                self.assertEqual(statuses[0].devices, ("Fixture Keyboard",))
                self.assertEqual(statuses[0].backend, "evdev")
            finally:
                backend.stop(timeout=1.5)
            self.assertFalse(backend._thread.is_alive())
            self.assertEqual(backend.status.state, "stopped")

    def test_reads_key_events_from_fifo_device(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            input_root = root / "input"
            sysfs = root / "sys"
            input_root.mkdir()
            write_sysfs_device(sysfs, "event0", name="FIFO Keyboard")
            fifo = input_root / "event0"
            os.mkfifo(fifo)

            events = []
            statuses = []
            backend = EvdevBackend(
                events.append, statuses.append,
                input_root=input_root, sysfs_root=sysfs, poll_interval=0.05,
            )
            backend.start()
            try:
                self.assertTrue(wait_until(lambda: any(s.state == "listening" for s in statuses)))
                raw = b"".join([
                    INPUT_EVENT.pack(1, 0, EV_KEY, 30, 1),      # A down -> normal
                    INPUT_EVENT.pack(1, 1, EV_KEY, 30, 2),      # A repeat -> ignored
                    INPUT_EVENT.pack(1, 2, EV_KEY, 30, 0),      # A up -> ignored
                    INPUT_EVENT.pack(1, 3, EV_KEY, 57, 1),      # Space -> space
                    INPUT_EVENT.pack(1, 4, EV_KEY, 28, 1),      # Enter -> enter
                    INPUT_EVENT.pack(1, 5, EV_KEY, 96, 1),      # Numpad Enter -> enter
                    INPUT_EVENT.pack(1, 6, EV_KEY, 1, 1),       # Escape -> escape
                    INPUT_EVENT.pack(1, 7, EV_KEY, 0x110, 1),   # Mouse button -> ignored
                    INPUT_EVENT.pack(1, 8, EV_REL, 0, 1),       # Mouse motion -> ignored
                    INPUT_EVENT.pack(1, 9, EV_KEY, 48, 1),      # B down -> normal
                    INPUT_EVENT.pack(1, 10, EV_KEY, 48, 1),     # B down again -> normal
                ])
                # Write in two chunks to exercise carry-over buffering.
                with open(fifo, "wb", buffering=0) as writer:
                    writer.write(raw[: INPUT_EVENT.size * 2 + 5])
                    time.sleep(0.05)
                    writer.write(raw[INPUT_EVENT.size * 2 + 5:])
                self.assertTrue(wait_until(lambda: len(events) >= 7))
                self.assertEqual(events, ["normal", "space", "enter", "enter", "escape", "normal", "normal"])
                listening = [s for s in statuses if s.state == "listening"][0]
                self.assertEqual(listening.devices, ("FIFO Keyboard",))
            finally:
                backend.stop(timeout=1.5)
            self.assertFalse(backend._thread.is_alive())

    def test_no_devices_reports_unavailable(self):
        with tempfile.TemporaryDirectory() as tmp:
            statuses = []
            backend = EvdevBackend(
                lambda _kind: None, statuses.append,
                input_root=Path(tmp) / "input", sysfs_root=Path(tmp) / "sys",
                poll_interval=0.05,
            )
            backend.start()
            try:
                self.assertTrue(wait_until(lambda: bool(statuses)))
                self.assertEqual(statuses[0].state, "unavailable")
                self.assertEqual(statuses[0].devices, ())
            finally:
                backend.stop(timeout=1.5)


if __name__ == "__main__":
    unittest.main()
