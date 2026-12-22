import json
import tempfile
import time
import unittest
from pathlib import Path

from bridge import Bridge, Settings, Storage
from streaming import StreamingStore, apply_profile


class StreamingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.storage = Storage(self.root / "data")
        self.store = StreamingStore(self.storage)

    def test_defaults_opt_in(self):
        self.assertFalse(self.store.auto_load)
        self.assertFalse(self.store.auto_connect)

    def test_profiles_by_id_and_preserve_connection(self):
        self.store.put("a", "Same name", Settings(blink_gain=2, pitch_offset=-5, swap_eyes=True))
        self.store.put("b", "Same name", Settings(blink_gain=1))
        reloaded = StreamingStore(self.storage)
        result = apply_profile(
            Settings(udp_port=11112, vts_port=8002, fps=30, demo=True),
            reloaded.profiles["a"]["settings"],
        )
        self.assertEqual((result.blink_gain, result.pitch_offset, result.swap_eyes), (2, -5, True))
        self.assertEqual(
            (result.udp_port, result.vts_port, result.fps, result.demo), (11112, 8002, 30, True)
        )
        self.assertEqual(reloaded.profiles["b"]["settings"]["blink_gain"], 1)

    def test_backup_roundtrip_and_no_credentials(self):
        self.storage.save_token(8001, "SECRET_TOKEN")
        self.store.put("a", "Model", Settings(mouth_gain=2))
        self.store.auto_load = True
        self.store.auto_connect = True
        self.store.save()
        path = self.root / "backup.json"
        self.store.export(path, Settings(demo=True, head_gain=2))
        self.assertEqual(json.loads(path.read_text())["format"], "Mimovira backup")
        self.assertNotIn("SECRET_TOKEN", path.read_text())
        self.assertNotIn("tokens", path.read_text())
        result, profiles, auto, connect = self.store.read_backup(path)
        self.assertFalse(result.demo)
        self.assertEqual(result.head_gain, 2)
        self.assertEqual(profiles["a"]["settings"]["mouth_gain"], 2)
        self.assertTrue(auto and connect)

    def test_import_earlier_backup_format(self):
        path = self.root / "earlier.json"
        self.store.export(path, Settings(head_gain=1.2))
        data = json.loads(path.read_text(encoding="utf-8"))
        data["format"] = "LiveLinkFace-VTS backup"
        path.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(self.store.read_backup(path)[0].head_gain, 1.2)

    def test_reject_invalid_backup(self):
        path = self.root / "backup.json"
        self.store.export(path, Settings())
        data = json.loads(path.read_text())
        data["settings"]["blink_gain"] = 99
        path.write_text(json.dumps(data))
        with self.assertRaises(ValueError):
            self.store.read_backup(path)
        data["settings"]["blink_gain"] = 1
        data["settings"]["swap_eyes"] = "false"
        path.write_text(json.dumps(data))
        with self.assertRaises(ValueError):
            self.store.read_backup(path)

    def test_no_overwrite_active_files(self):
        with self.assertRaises(ValueError):
            self.store.export(self.storage.directory / "tokens.json", Settings())

    def test_invalid_phone_packets_do_not_keep_status_alive(self):
        bridge = Bridge(Settings(), self.storage)
        bridge.state.last_received = time.monotonic() - 3
        bridge.state.last_packet = time.monotonic()
        bridge.state.rx_fps = 60
        result = bridge.snapshot()
        self.assertIn("interrupted", result.phone)
        self.assertEqual(result.rx_fps, 0)
