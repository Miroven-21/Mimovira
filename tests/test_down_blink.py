import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path

from bridge import FaceFrame, Mapper, Settings, Storage
from mapping_lab import MappingCapture, evaluate


def f(left=0, right=0, down=0, **kw):
    return FaceFrame(
        "test",
        "test",
        dict(EyeBlinkLeft=left, EyeBlinkRight=right, EyeLookDownLeft=down, EyeLookDownRight=down, **kw),
        "test",
        1,
    )


class DownBlinkTests(unittest.TestCase):
    def setUp(self):
        self.s = Settings(fast_blink=True, blink_threshold=0.55, blink_smoothing_ms=0, blink_gain=1)
        self.m = Mapper()

    def eyes(self, frame, t, s=None):
        x = self.m.map(frame, s or self.s, t)
        return x["EyeOpenLeft"], x["EyeOpenRight"]

    def test_looking_down_alone_not_closed(self):
        for i in range(30):
            self.assertGreater(min(self.eyes(f(0.22, 0.22, 0.65), i * 0.016)), 0.5)

    def test_weak_blink_down_detected_but_straight_unchanged(self):
        self.assertGreater(min(self.eyes(f(0.44, 0.44), 0)), 0)
        self.assertEqual(self.eyes(f(0.44, 0.44, 0.65), 0.016), (0, 0))

    def test_gaze_drops_on_close_and_hold_reopens(self):
        self.eyes(f(0.15, 0.15, 0.65), 0)
        self.assertEqual(self.eyes(f(0.44, 0.44), 0.1), (0, 0))
        self.assertEqual(self.eyes(f(0.35, 0.35), 1), (0, 0))
        self.assertGreater(min(self.eyes(f(0.15, 0.15, 0.65), 1.016)), 0.5)

    def test_wink_independent_and_swap(self):
        self.assertEqual(self.eyes(f(0.44, 0, 0.65), 0), (0, 1))
        self.m.reset()
        self.assertEqual(self.eyes(f(0.44, 0, 0.65), 0, replace(self.s, swap_eyes=True)), (1, 0))

    def test_disabled_and_expired_context(self):
        self.assertGreater(
            min(self.eyes(f(0.44, 0.44, 0.65), 0, replace(self.s, down_blink_assist=0))), 0
        )
        self.eyes(f(0, 0, 0.65), 0.1)
        self.assertGreater(min(self.eyes(f(0.44, 0.44), 0.5)), 0)

    def test_nonfast_and_calibrated_baseline(self):
        s = replace(
            self.s,
            fast_blink=False,
            blink_zero=(0.2, 0.2),
            blink_closed=(0.8, 0.8),
            blink_smoothing_ms=40,
        )
        self.eyes(f(0.2, 0.2, 0.65), 0, s)
        self.assertEqual(self.eyes(f(0.47, 0.47, 0.65), 0.016, s), (0, 0))

    def test_neutral_down_gaze_is_calibrated_out(self):
        s = replace(self.s, gaze_zero=(0, -0.65, 0, -0.65))
        self.assertGreater(min(self.eyes(f(0.44, 0.44, 0.65), 0, s)), 0)

    def test_disable_clears_latch_and_reset(self):
        self.eyes(f(0.44, 0.44, 0.65), 0)
        self.assertGreater(min(self.eyes(f(0.35, 0.35), 0.02, replace(self.s, down_blink_assist=0))), 0)
        self.m.reset()
        self.assertGreater(min(self.eyes(f(0.35, 0.35), 0.03)), 0)

    def test_tracking_lab_mid_latch(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = time.monotonic()
            path = Path(tmp) / "capture.jsonl"
            self.eyes(f(0.44, 0.44, 0.65), t - 0.1)
            c = MappingCapture(path)
            for i, fr in enumerate([f(0.35, 0.35), f(0.35, 0.35), f(0.1, 0.1, 0.6)]):
                now = t + i * 0.02
                ctx = c.before(self.m, self.s, fr, now, now)
                out = self.m.map(fr, self.s, now)
                c.after(ctx, self.s, fr.values, out, 0.1)
            c.close()
            self.assertEqual(evaluate(path, self.s)["baseline_max_error"], 0)

    def test_saved_setting(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Storage(Path(tmp))
            store.save_settings(replace(self.s, down_blink_assist=0.9))
            self.assertEqual(store.load_settings().down_blink_assist, 0.9)
        with self.assertRaises(ValueError):
            replace(self.s, down_blink_assist=2).validate()
