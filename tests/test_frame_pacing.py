import json
import tempfile
import threading
import time
import unittest
from pathlib import Path

from bridge import Bridge, Settings, Storage
from diagnostics import Diagnostics, pace_frame
from tests.test_bridge import MockVTS, until


class SlowScanVTS(MockVTS):
    def __init__(self):
        super().__init__()
        self.scan_started = threading.Event()
        self.scan_finished = threading.Event()

    def exchange(self, ws):
        owner = self

        class Wrapped:
            def __iter__(self):
                for raw in ws:
                    request = json.loads(raw)
                    if (
                        request["messageType"] == "Live2DParameterListRequest"
                        and owner.count("Live2DParameterListRequest") >= 1
                    ):
                        owner.scan_started.set()
                        time.sleep(0.35)
                        owner.scan_finished.set()
                    yield raw

            def send(self, data):
                return ws.send(data)

        super().exchange(Wrapped())


class FramePacingTests(unittest.TestCase):
    def test_on_time_cadence(self):
        self.assertEqual(pace_frame(0, 0.010, 60), (1 / 60, 0))

    def test_slow_ack_does_not_force_half_rate(self):
        deadline = 0.0
        for i in range(100):
            finish = deadline + 0.018
            deadline, missed = pace_frame(deadline, finish, 60)
            self.assertEqual((deadline, missed), (finish, 1))
        self.assertAlmostEqual(deadline, 1.8)

    def test_large_overrun_no_catchup_burst(self):
        deadline, missed = pace_frame(0, 0.073, 50)
        self.assertEqual((deadline, missed), (0.073, 3))
        following, missed = pace_frame(deadline, 0.075, 50)
        self.assertAlmostEqual(following, 0.093)
        self.assertEqual(missed, 0)

    def test_interval_statistics_and_idle_reset(self):
        d = Diagnostics()
        for start in (1.0, 1.016, 1.033, 1.083):
            d.injected(start, start + 0.001, None)
        h = d.view(1.085, True, False)
        self.assertAlmostEqual(h.send_interval_p95_ms, 50.0)
        self.assertAlmostEqual(h.send_interval_max_ms, 50.0)
        d.idle()
        self.assertIsNone(d.view(1.085, True, False).send_interval_max_ms)

    def test_slow_background_scan_does_not_stop_injection(self):
        with tempfile.TemporaryDirectory() as tmp, SlowScanVTS() as mock:
            e = Bridge(Settings(demo=True, vts_port=mock.port), Storage(Path(tmp)))
            e.start()
            try:
                until(lambda: e.snapshot().sent >= 5)
                e.scan_requested.set()
                self.assertTrue(mock.scan_started.wait(2))
                before = e.snapshot().sent
                self.assertTrue(mock.scan_finished.wait(2))
                self.assertGreaterEqual(e.snapshot().sent - before, 8)
                until(lambda: (e.snapshot().health.scan_ms or 0) >= 300)
                self.assertEqual(mock.count("AuthenticationTokenRequest"), 1)
                self.assertTrue(e.snapshot().connected)
            finally:
                e.stop()
                until(lambda: not e.running)
