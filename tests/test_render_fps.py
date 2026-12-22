import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock

from bridge import APIError, Bridge, Settings, Storage
from tests.test_bridge import MockVTS, until


class RenderServer(MockVTS):
    fps = 54

    def exchange(self, ws):
        server = self

        class Proxy:
            def __iter__(self):
                return iter(ws)

            def send(self, data):
                reply = json.loads(data)
                if reply.get("messageType") == "StatisticsResponse":
                    reply["data"] = {"framerate": server.fps}
                ws.send(json.dumps(reply))

        super().exchange(Proxy())


class RenderTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.storage = Storage(Path(tmp.name))
        self.bridge = Bridge(Settings(), self.storage)
        self.bridge._status("test", True)
        self.session = threading.Event()
        self.client = Mock()

    def read(self, value):
        self.client.request.return_value = {"framerate": value}
        self.bridge._read_render_fps(self.client, self.session)
        return self.bridge.snapshot().vts_fps

    def test_nonnegative_numbers_only(self):
        self.assertEqual(self.read(0), 0)
        self.assertEqual(self.read(54.4), 54.4)
        for bad in (True, None, "54", -1, float("inf"), float("nan")):
            self.assertIsNone(self.read(bad))

    def test_expired_disconnected_and_late(self):
        self.assertEqual(self.read(54), 54)
        self.bridge.state.vts_fps_at = time.monotonic() - 3
        self.assertIsNone(self.bridge.snapshot().vts_fps)
        self.read(43)
        self.bridge._status("disconnected", False)
        self.assertIsNone(self.read(58))
        self.bridge._status("reconnected", True)
        self.session.set()
        self.assertIsNone(self.read(51))

    def test_unavailable_without_disconnect(self):
        for error in (TimeoutError(), APIError(50, "denied")):
            self.client.request.side_effect = None
            self.read(54)
            self.client.request.side_effect = error
            self.assertIsNone(self.read(None))
            self.assertTrue(self.bridge.snapshot().connected)

    def test_background_statistics_independent_of_tracking(self):
        with RenderServer() as mock:
            e = Bridge(Settings(demo=True, fps=60, vts_port=mock.port), self.storage)
            e.want_render_fps.set()
            e.start()
            try:
                until(lambda: e.snapshot().vts_fps == 54, seconds=4)
                mock.fps = 37
                until(lambda: e.snapshot().vts_fps == 37, seconds=4)
                self.assertGreater(e.snapshot().tx_fps, 45)
                self.assertLessEqual(mock.count("StatisticsRequest"), 3)
            finally:
                e.stop()
                until(lambda: not e.running)
            self.assertIsNone(e.snapshot().vts_fps)
