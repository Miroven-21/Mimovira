import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bridge import Bridge, Settings, Storage
from performance_report import PerformanceReport


class ReportTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.engine = Bridge(Settings(), Storage(Path(folder.name)))
        self.rec = PerformanceReport()
        self.rec.begin()
        self.engine.diagnostics.take_samples()

    def test_metrics_and_privacy(self):
        d = self.engine.diagnostics
        self.engine.state.source = "PRIVATE"
        self.engine.state.values = {"EyeOpenLeft": 0.5}
        self.engine.log("PRIVATE")
        d.injected(1, 1.04, 0.99)
        d.missed_slots, d.capacity_skips = 4, 1
        self.rec.last -= 1
        self.rec.sample(self.engine, final=True)
        self.rec.sample(self.engine)
        data = self.rec.export("test")
        self.assertEqual(len(data["samples"]), 1)
        row = data["samples"][0]
        self.assertEqual((row["ack_p95_ms"], row["age_at_send_p95_ms"]), (40, 10))
        self.assertEqual((row["capacity_skips"], row["scheduler_skips"]), (1, 3))
        self.assertNotIn("PRIVATE", json.dumps(data))
        self.assertNotIn("EyeOpenLeft", json.dumps(data))

    @patch("performance_report.working_set", return_value=None)
    def test_rollover_and_reset(self, ram):
        for i in range(905):
            self.rec.last -= 1
            self.engine.state.received += 1
            self.rec.sample(self.engine)
        self.assertEqual(len(self.rec.rows), 900)
        self.assertEqual(self.rec.rows[0]["phone_packets"], 1)
        self.rec.begin()
        with self.assertRaises(ValueError):
            self.rec.export("test")
