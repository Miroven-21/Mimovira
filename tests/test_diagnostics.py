import socket
import tempfile
import time
import unittest
from pathlib import Path

from bridge import Bridge, Settings, Storage
from diagnostics import Diagnostics, advance_deadline
from tests.test_bridge import MockVTS, packet, until


class DiagnosticsTests(unittest.TestCase):
    def test_bounded_ack_window_and_p95(self):
        d = Diagnostics()
        for i in range(200):
            d.injected(i, i + 0.010, i - 0.005)
        h = d.view(199.02, True, True)
        self.assertEqual(len(d.acks), 120)
        self.assertAlmostEqual(h.frame_age_ms, 5)
        self.assertAlmostEqual(h.ack_ms, 10)
        self.assertAlmostEqual(h.ack_p95_ms, 10)
        self.assertIsNone(d.view(202, True, True).ack_ms)
        self.assertIsNone(d.view(199.02, True, False).frame_age_ms)
        self.assertIsNone(d.view(199.02, False, True).ack_ms)

    def test_arrival_jitter_gaps_and_source_switch(self):
        d = Diagnostics()
        for t in (1, 1.016, 1.034):
            d.arrival(t)
        self.assertAlmostEqual(d.view(1.034, False, True).jitter_ms, 2)
        d.arrival(1.234)
        h = d.view(1.234, False, True)
        self.assertEqual(h.gaps, 1)
        self.assertAlmostEqual(h.longest_gap_ms, 200)
        self.assertIsNone(h.jitter_ms)
        d.source_changed()
        d.arrival(100)
        self.assertEqual(d.gaps, 1)

    def test_schedule_skips_overdue_slots(self):
        self.assertEqual(advance_deadline(0, 0.01, 50), (0.02, 0))
        deadline, missed = advance_deadline(0, 0.073, 50)
        self.assertEqual(missed, 3)
        self.assertAlmostEqual(deadline, 0.08)
        self.assertGreater(deadline, 0.073)

    def test_disconnect_clears_timing_not_counters(self):
        d = Diagnostics()
        d.gaps = 2
        d.reconnects = 1
        d.injected(1, 1.01, 0.999)
        d.scan_ms = 3
        d.disconnected()
        h = d.view(1.01, True, True)
        self.assertIsNone(h.ack_ms)
        self.assertIsNone(h.scan_ms)
        self.assertEqual((h.gaps, h.reconnects), (2, 1))

    def test_demo_has_no_phone_latency(self):
        d = Diagnostics()
        d.injected(1, 1.01, None)
        h = d.view(1.02, True, False)
        self.assertIsNone(h.frame_age_ms)
        self.assertAlmostEqual(h.ack_ms, 10)

    def test_live_loopback_timing_and_gap(self):
        with tempfile.TemporaryDirectory() as tmp, MockVTS() as mock:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as reserve:
                reserve.bind(("127.0.0.1", 0))
                port = reserve.getsockname()[1]
            e = Bridge(Settings(udp_port=port, vts_port=mock.port), Storage(Path(tmp)))
            e.start()
            try:
                until(lambda: e.snapshot().connected)
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
                    sender.sendto(packet(), ("127.0.0.1", port))
                    until(lambda: e.snapshot().health.frame_age_ms is not None)
                    time.sleep(0.13)
                    sender.sendto(packet(), ("127.0.0.1", port))
                    until(lambda: e.snapshot().health.gaps == 1)
                h = e.snapshot().health
                self.assertGreaterEqual(h.ack_ms, 0)
                self.assertGreaterEqual(h.longest_gap_ms, 100)
                self.assertIsNotNone(h.scan_ms)
            finally:
                e.stop()
                until(lambda: not e.running)
            self.assertIsNone(e.snapshot().health.ack_ms)

    def test_reconnect_counter(self):
        with tempfile.TemporaryDirectory() as tmp, MockVTS(disconnect_once=True) as mock:
            e = Bridge(Settings(demo=True, vts_port=mock.port), Storage(Path(tmp)))
            e.start()
            try:
                until(lambda: e.snapshot().health.reconnects == 1 and e.snapshot().sent > 1, seconds=6)
                self.assertIsNone(e.snapshot().health.frame_age_ms)
            finally:
                e.stop()
                until(lambda: not e.running)
