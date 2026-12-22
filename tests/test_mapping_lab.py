import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path

from bridge import Bridge, FaceFrame, Mapper, Settings, Storage
from mapping_lab import MappingCapture, evaluate, replay_mapping


class MappingLabTests(unittest.TestCase):
    def test_capture_midstream_reproduces_and_compares(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "trace.jsonl"
            s = Settings(advanced_filter=True, fast_blink=True)
            m = Mapper()
            t = time.monotonic()
            f = FaceFrame(
                "private device", "private subject", {"EyeBlinkLeft": 0.1, "HeadYaw": 0.2}, "ARKit", 1
            )
            m.map(f, s, t - 0.01)
            c = MappingCapture(path)
            c.mark_neutral()
            for i in range(12):
                if i == 6:
                    m.reset()
                    s = replace(s, blink_gain=1.4)
                f = replace(
                    f,
                    frame_number=i,
                    values={"EyeBlinkLeft": 0.8 if i in (4, 5, 8) else 0.1, "HeadYaw": 0.02 * i},
                )
                now = t + i * 0.016
                ctx = c.before(m, s, f, now, now - 0.002)
                out = m.map(f, s, now)
                c.after(ctx, s, f.values, out, 0.1)
            c.close()
            result = evaluate(path, replace(s, blink_gain=0.4, fast_blink=False))
            self.assertEqual(result["mapping_ticks"], 12)
            self.assertEqual(result["baseline_max_error"], 0)
            self.assertEqual(result["baseline"]["neutral_segments"], 1)
            self.assertNotIn("private device", path.read_text())
            self.assertNotIn("private subject", path.read_text())
            self.assertNotEqual(
                result["baseline"]["channels"]["EyeOpenLeft"],
                result["candidate"]["channels"]["EyeOpenLeft"],
            )

    def test_bridge_hook_keeps_mapper_output_identical(self):
        with tempfile.TemporaryDirectory() as tmp:
            s = Settings()
            b = Bridge(s, Storage(Path(tmp)))
            t = time.monotonic()
            b.capture = MappingCapture(Path(tmp) / "trace.jsonl")
            frame = FaceFrame("d", "s", {"EyeBlinkRight": 0.4}, "ARKit", 1)
            b.latest = (frame, t)
            out, valid = b._mapped(t)
            self.assertTrue(valid)
            self.assertEqual(out, Mapper().map(frame, s, t))
            b.stop_capture()
            self.assertIsNone(b.capture)
            self.assertEqual(evaluate(Path(tmp) / "trace.jsonl", s)["baseline_max_error"], 0)

    def test_incomplete_replay_is_rejected(self):
        with self.assertRaises(ValueError):
            list(replay_mapping([{"type": "header"}]))

    def test_capture_requires_connection(self):
        with tempfile.TemporaryDirectory() as tmp:
            b = Bridge(Settings(), Storage(Path(tmp)))
            with self.assertRaises(ValueError):
                b.start_capture(Path(tmp) / "trace.jsonl")

    def test_expiration(self):
        with tempfile.TemporaryDirectory() as tmp:
            c = MappingCapture(Path(tmp) / "trace.jsonl")
            self.assertIsNone(
                c.before(
                    Mapper(), Settings(), FaceFrame("", "", {}, "demo", 1), c.started + 61, c.started
                )
            )
            self.assertTrue(c.expired)
            c.close()
