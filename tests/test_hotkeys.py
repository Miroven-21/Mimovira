import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path
from queue import Empty, Queue

from bridge import FaceFrame, Mapper, Settings, Storage
from hotkeys import GlobalHotkey, Hotkey, load_hotkey, next_blink_sync, save_hotkey


class FakeBackend:
    def __init__(self):
        self.active = {}
        self.messages = Queue()
        self.removed = []

    def register(self, ident, config):
        if config.key == "F8":
            return False
        self.active[ident] = config
        return True

    def unregister(self, ident):
        self.removed.append(ident)
        del self.active[ident]

    def poll(self):
        while True:
            try:
                yield self.messages.get_nowait()
            except Empty:
                return


class HotkeyTests(unittest.TestCase):
    def test_toggle_only_two_modes(self):
        self.assertEqual(next_blink_sync("never"), "always")
        self.assertEqual(next_blink_sync("always"), "never")
        self.assertEqual(next_blink_sync("when_turning"), "always")

    def test_persistence_independent_from_tracking_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            storage = Storage(Path(tmp))
            old = Settings(blink_gain=2, blink_sync="always")
            storage.save_settings(old)
            self.assertEqual(load_hotkey(storage), Hotkey())
            custom = Hotkey(False, "Shift", "F5")
            save_hotkey(storage, custom)
            self.assertEqual(load_hotkey(storage), custom)
            self.assertEqual(storage.load_settings().blink_gain, 2)
            self.assertEqual(storage.load_settings().blink_sync, "always")

    def test_invalid_bindings(self):
        for config in (
            Hotkey(key="F12"),
            Hotkey(key="Z", modifiers="None"),
            Hotkey(key="F", modifiers="None"),
            Hotkey(key="4", modifiers="None"),
            Hotkey(modifiers="bad"),
        ):
            with self.assertRaises(ValueError):
                config.validate()

    def test_registration_conflict_and_release(self):
        backend = FakeBackend()
        service = GlobalHotkey(lambda: backend)
        try:
            self.assertTrue(service.configure(Hotkey())[0])
            self.assertFalse(service.configure(Hotkey(key="F8"))[0])
            self.assertEqual(list(backend.active.values()), [Hotkey()])
            self.assertTrue(service.configure(Hotkey(key="F7"))[0])
            self.assertEqual(list(backend.active.values()), [Hotkey(key="F7")])
            self.assertTrue(service.configure(Hotkey(enabled=False))[0])
            self.assertFalse(backend.active)
            self.assertTrue(service.configure(Hotkey())[0])
        finally:
            service.close()
        self.assertFalse(backend.active)

    def test_only_active_id_delivers_events(self):
        backend = FakeBackend()
        service = GlobalHotkey(lambda: backend)
        try:
            service.configure(Hotkey())
            ident = next(iter(backend.active))
            backend.messages.put(999)
            backend.messages.put(ident)
            deadline = time.monotonic() + 1
            n = 0
            while time.monotonic() < deadline and not n:
                n += service.drain()
                time.sleep(0.01)
            self.assertEqual(n, 1)
            self.assertEqual(service.drain(), 0)
        finally:
            service.close()

    def test_toggle_preserves_other_settings_and_maps_eyes(self):
        s = Settings(fast_blink=True, blink_gain=1.5, eye_occlusion_hold=True)
        frame = FaceFrame("test", "test", {"EyeBlinkLeft": 1}, "test", 1)
        m = Mapper()
        a = m.map(frame, s, 0)
        synced = replace(s, blink_sync=next_blink_sync(s.blink_sync))
        b = m.map(frame, synced, 0.016)
        c = m.map(frame, replace(synced, blink_sync=next_blink_sync(synced.blink_sync)), 0.032)
        self.assertEqual((a["EyeOpenLeft"], a["EyeOpenRight"]), (0, 1))
        self.assertEqual((b["EyeOpenLeft"], b["EyeOpenRight"]), (0, 0))
        self.assertEqual((c["EyeOpenLeft"], c["EyeOpenRight"]), (0, 1))
        self.assertEqual(replace(synced, blink_sync="never"), s)
