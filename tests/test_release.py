"""Regression cases for interrupted writes, session boundaries and user-owned files."""

import json
import threading
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import headless
import model_support
import privacy
import tracking_lab
from bridge import Bridge, Storage, Settings
from hotkeys import GlobalHotkey, Hotkey
from persistence import exclusive, JOURNAL
from streaming import StreamingStore
from tests.test_bridge import frame, MockVTS, until
from tests.test_hotkeys import FakeBackend
from vts_client import APIError, AuthDenied, VTSClient


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.storage = Storage(self.folder / "data")
        self.store = StreamingStore(self.storage)
        self.storage.save_settings(Settings(head_gain=1.1))
        self.store.put("one", "One", Settings())
        self.settings = self.storage.directory / "settings.json"

    def interrupt(self, error):
        write = self.storage._write

        def fail(name, data):
            if name == "streaming.json":
                raise error
            write(name, data)

        with patch.object(self.storage, "_write", side_effect=fail):
            with self.assertRaises(type(error)):
                self.store.restore(Settings(head_gain=1.7), {}, True, True)

    def test_rollback(self):
        original = self.settings.read_bytes(), self.store.path.read_bytes()
        self.interrupt(OSError("disk unavailable"))
        self.assertEqual(original, (self.settings.read_bytes(), self.store.path.read_bytes()))
        self.assertFalse(self.store.auto_connect)
        self.assertIn("one", self.store.profiles)
        self.assertFalse((self.storage.directory / JOURNAL).exists())

    def test_interrupted_process(self):
        original = self.settings.read_bytes()
        self.interrupt(KeyboardInterrupt())
        self.assertTrue((self.storage.directory / JOURNAL).exists())
        self.assertNotEqual(self.settings.read_bytes(), original)
        fresh = Storage(self.storage.directory)
        self.assertEqual(self.settings.read_bytes(), original)
        self.assertIn("one", StreamingStore(fresh).profiles)
        self.assertFalse((fresh.directory / JOURNAL).exists())

    def test_restore_round_trip(self):
        backup = self.folder / "copy.json"
        self.store.preferences(True, False)
        self.store.export(backup, Settings(head_gain=1.6))
        self.store.delete("one")
        self.store.restore(*self.store.read_backup(backup))
        fresh = Storage(self.storage.directory)
        self.assertEqual(fresh.load_settings().head_gain, 1.6)
        reread = StreamingStore(fresh)
        self.assertIn("one", reread.profiles)
        self.assertTrue(reread.auto_load)

    def test_failed_delete_does_not_commit_later(self):
        with patch.object(self.storage, "_write", side_effect=OSError):
            with self.assertRaises(OSError):
                self.store.delete("one")
        self.store.preferences(True, False)
        self.assertIn("one", StreamingStore(self.storage).profiles)

    def test_explicit_repair_only(self):
        data = dict(self.store.data(), auto_load="no", auto_connect=True)
        data["profiles"]["invalid"] = None
        self.store.path.write_text(json.dumps(data))
        original = self.store.path.read_bytes()
        recovered = StreamingStore(self.storage)
        self.assertEqual(list(recovered.profiles), ["one"])
        self.assertFalse(recovered.auto_connect)
        with self.assertRaises(ValueError):
            recovered.preferences(False, True)
        self.assertEqual(self.store.path.read_bytes(), original)
        copy = recovered.recovery
        self.assertEqual(copy.read_bytes(), original)
        recovered.repair()
        self.assertEqual(copy.read_bytes(), original)
        self.assertIsNone(StreamingStore(self.storage).recovery)

    def test_stale_writers(self):
        other = Storage(self.storage.directory)
        stale = StreamingStore(other)
        self.store.delete("one")
        self.storage.save_settings(Settings(head_gain=1.7))
        with self.assertRaises(ValueError):
            stale.preferences(True, False)
        with self.assertRaises(ValueError):
            other.save_settings(Settings())
        self.assertEqual(StreamingStore(other).profiles, {})
        self.assertEqual(other.load_settings().head_gain, 1.7)

    def test_exclusive_session(self):
        with exclusive(self.folder, ".session.lock"):
            with self.assertRaises(OSError), exclusive(self.folder, ".session.lock"):
                self.fail("Second application reached its session")
        with exclusive(self.folder, ".session.lock"):
            pass

    def test_stop_clears_samples(self):
        engine = Bridge(Settings(), self.storage)
        engine.eye_samples = [1, 2]
        engine.latest = frame(), time.monotonic()
        engine.state.values = {"EyeOpenLeft": 0.2}
        engine._terminate("Stopped for test")
        self.assertIsNone(engine.latest)
        self.assertIsNone(engine.eye_samples)
        self.assertEqual(engine.state.values, {})

    def test_calibration_rejects_invalid_and_failed_write(self):
        settings = Settings()
        engine = Bridge(settings, self.storage)
        engine.latest = frame({"HeadYaw": float("nan")}), time.monotonic()
        with self.assertRaises(ValueError):
            engine.calibrate(persist=True)
        engine.latest = frame({"HeadYaw": 0.1}), time.monotonic()
        with patch.object(self.storage, "save_settings", side_effect=OSError):
            with self.assertRaises(OSError):
                engine.calibrate(persist=True)
        self.assertEqual(engine.settings, settings)

    def test_erasure_and_owner_binding(self):
        phone = self.storage.directory / "phone.json"
        phone.write_text("{}")
        self.storage.save_token(8001, "synthetic")
        self.assertIsNone(self.storage.load_token(8001, "different owner"))
        privacy.forget(self.storage, "approval")
        self.assertIsNone(self.storage.load_token(8001))
        self.assertTrue(phone.exists())
        privacy.forget(self.storage, "phone")
        self.assertFalse(phone.exists())
        self.assertTrue(self.settings.exists())

    def test_undo_leaves_manual_and_edited_rows(self):
        model = self.folder / "a.vtube.json"
        doc = dict(
            ModelID="a",
            ParameterSettings=[
                dict(Input="LLFBodyX", OutputLive2D="ParamBodyAngleX"),
                dict(Input="FaceAngleY", OutputLive2D="ParamBodyAngleY"),
                dict(Input="FaceAngleZ", OutputLive2D="ParamBodyAngleZ"),
            ],
        )
        model.write_text(json.dumps(doc))
        self.assertEqual(model_support.plan(model, True)[2], [])
        model_support.patch_model(model)
        updated = json.loads(model.read_text())
        updated["ParameterSettings"][1]["custom"] = True
        model.write_text(json.dumps(updated))
        model_support.patch_model(model, True)
        rows = json.loads(model.read_text())["ParameterSettings"]
        self.assertEqual([r["Input"] for r in rows], ["LLFBodyX", "LLFBodyY", "FaceAngleZ"])
        self.assertTrue(rows[1]["custom"])

    def test_failed_receipt_rolls_back_model(self):
        model = self.folder / "m.vtube.json"
        model.write_text(
            json.dumps(
                dict(
                    ModelID="x", ParameterSettings=[dict(Input="Brows", OutputLive2D="ParamBrowLY")]
                )
            )
        )
        original = model.read_bytes()
        with patch.object(model_support, "write_json", side_effect=OSError):
            with self.assertRaises(OSError):
                model_support.patch_model(model)
        self.assertEqual(model.read_bytes(), original)

    def test_trace_limits(self):
        trace = self.folder / "demo.jsonl"
        trace.write_text('{"type":"header","version":1}\n{"type":"end"}\n')
        for limit in ("MAX_LINE", "MAX_BYTES", "MAX_ROWS"):
            with self.subTest(limit=limit), patch.object(tracking_lab, limit, 1):
                with self.assertRaises(ValueError):
                    tracking_lab.load(trace)

    def test_headless_sends_and_joins(self):
        with MockVTS() as server:
            e = Bridge(Settings(demo=True, vts_port=server.port), self.storage)

            def stop_after_frames(*args, **kwargs):
                until(lambda: e.snapshot().sent >= 4)
                e.stop()

            headless.run(e, stop_after_frames)
            self.assertGreaterEqual(e.snapshot().sent, 4)
            self.assertFalse(any(t.is_alive() for t in e.threads))

    def test_monitor_loss_stops_the_whole_session(self):
        engine = Bridge(Settings(demo=True), self.storage)
        engine.state.connected = True
        engine.scan_requested.set()
        with patch("bridge.local_connection") as connection, patch("bridge.VTSClient") as client:
            connection.return_value.__enter__.return_value = (Mock(), "test")
            client.return_value.request.return_value = {"authenticated": False}
            engine._model_monitor(8001, "test-token", threading.Event(), "test")
        self.assertTrue(engine.stop_event.is_set())
        self.assertFalse(engine.state.connected)
        self.assertNotIn("test-token", str(engine.logs))

    def test_auth_lost_on_live_and_control(self):
        for live in (True, False):
            ws = Mock()
            client = VTSClient(ws, threading.Event())
            ws.recv.return_value = json.dumps(
                dict(
                    requestID="mimovira-1",
                    messageType="APIError",
                    data=dict(errorID=8, message="private info"),
                )
            )
            with self.assertRaises(AuthDenied) as caught:
                if live:
                    client.send_live({}, Mock())
                    client.poll_live()
                else:
                    client.request("CurrentModelRequest")
            self.assertNotIn("private info", str(caught.exception))
        self.assertNotIn("private info", str(APIError(450, "private info")))

    def test_late_shortcut_is_discarded(self):
        backend = FakeBackend()
        worker = GlobalHotkey(lambda: backend)
        gate = threading.Event()
        try:
            self.assertTrue(worker.configure(Hotkey())[0])
            register = backend.register

            def late(ident, cfg):
                gate.wait(1)
                return register(ident, cfg)

            backend.register = late
            self.assertFalse(worker.configure(Hotkey(key="F7"), timeout=0.04)[0])
            gate.set()
            self.assertTrue(worker.configure(Hotkey())[0])
            self.assertEqual(list(backend.active.values()), [Hotkey()])
        finally:
            gate.set()
            worker.close()
