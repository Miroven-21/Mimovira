import math
import tempfile
import unittest
from pathlib import Path

from tracking_lab import Recorder, clean, compare, load, replay, summary, transitions


def fixture():
    rows = [{"type": "header", "version": 1}, {"type": "mark", "label": "neutral_start", "t_ns": 0}]
    for i, (raw, out) in enumerate(
        zip([0, 0, 0, 0.9, 0.9, 0, 0, 0.9, 0.9, 0], [1, 0.99, 1, 1, 0, 0, 1, 1, 0, 1])
    ):
        if i == 3:
            rows.append({"type": "mark", "label": "neutral_end", "t_ns": i * 10_000_000})
        rows.append(
            {
                "type": "frame",
                "t_ns": i * 10_000_000,
                "raw": {"eyeBlinkLeft": raw},
                "output": {"EyeOpenLeft": out},
                "processing_ms": 0.1,
            }
        )
    rows.append({"type": "end", "dropped": 0})
    return rows


class LabTests(unittest.TestCase):
    def test_record_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "a.jsonl"
            with Recorder(p) as r:
                self.assertTrue(r.mark("neutral_start"))
                self.assertTrue(r.frame({"a": 1, "bad": math.nan}, {"b": 0.5}, 0.2))
                r.mark("neutral_end")
            rows = load(p)
            self.assertEqual(rows[2]["raw"], {"a": 1})
            self.assertEqual(rows[-1]["dropped"], 0)
            self.assertFalse(r.mark("late"))

    def test_exclusive_file(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "a"
            p.write_text("keep")
            with self.assertRaises(FileExistsError):
                Recorder(p)
            self.assertEqual(p.read_text(), "keep")

    def test_replay(self):
        rows = fixture()
        dt = []

        def f(raw, t, d):
            dt.append(d)
            return {"EyeOpenLeft": 1 - raw["eyeBlinkLeft"]}

        new = list(replay(rows, f))
        self.assertIsNone(dt[0])
        self.assertAlmostEqual(dt[1], 0.01)
        self.assertEqual(transitions(new, "eyeBlinkLeft", "EyeOpenLeft")["lag_ms_p50"], 0)
        self.assertEqual(transitions(rows, "eyeBlinkLeft", "EyeOpenLeft")["lag_ms_p50"], 10)
        self.assertEqual(compare(rows, new, ["EyeOpenLeft"])["candidate"]["frames"], 10)

    def test_summary(self):
        s = summary(fixture(), ["EyeOpenLeft", "unknown"])
        self.assertEqual(s["frames"], 10)
        self.assertAlmostEqual(s["observed_frame_rate_hz"], 100)
        self.assertEqual(s["channels"]["EyeOpenLeft"]["neutral_samples"], 3)
        self.assertIsNone(s["channels"]["unknown"]["neutral_within_segment_sd"])

    def test_mismatched_trace(self):
        a = fixture()
        b = fixture()
        b[2]["raw"]["eyeBlinkLeft"] = 0.1
        with self.assertRaises(ValueError):
            compare(a, b, [])

    def test_incomplete(self):
        s = summary(fixture()[:-1])
        self.assertFalse(s["complete"])
        self.assertIsNone(s["recording_drops"])

    def test_missing_channel_breaks_edges(self):
        rows = fixture()
        rows[6]["output"] = {}
        self.assertEqual(transitions(rows, "eyeBlinkLeft", "EyeOpenLeft")["matched"], 1)

    def test_sanitize(self):
        self.assertEqual(clean({"a": float("inf"), "b": True, "c": 0.3, "d": "x"}), {"c": 0.3})


if __name__ == "__main__":
    unittest.main()
