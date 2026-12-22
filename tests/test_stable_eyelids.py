"""Check independent winks and recovery from noisy closed-eye readings."""

import math
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path

from bridge import FaceFrame, Mapper, Settings, Storage
from mapping_lab import MappingCapture, evaluate


def f(left=0, right=0, yaw=0, **kw):
    return FaceFrame(
        "test",
        "test",
        dict(EyeBlinkLeft=left, EyeBlinkRight=right, HeadYaw=math.radians(yaw), **kw),
        "test",
        1,
    )


class StableEyelidTests(unittest.TestCase):
    def setUp(self):
        self.s = Settings(blink_smoothing_ms=0, blink_gain=1)
        self.m = Mapper()

    def eyes(self, frame, t, s=None):
        out = self.m.map(frame, s or self.s, t)
        return out["EyeOpenLeft"], out["EyeOpenRight"]

    def test_noisy_wink_holds_and_releases_independently_both_sides(self):
        for left in (True, False):
            self.m.reset()
            side = 0 if left else 1
            self.eyes(f(), 0)
            for i, value in enumerate((0.60, 0.48, 0.62, 0.41, 0.58, 0.39)):
                fr = f(value, 0.12) if left else f(0.12, value)
                result = self.eyes(fr, (i + 1) * 0.016)
                self.assertEqual(result[side], 0)
                self.assertAlmostEqual(result[1 - side], 0.88)
            result = self.eyes(f(), 0.13)
            self.assertEqual(result, (1, 1))

    def test_fast_blink_does_not_release_at_legacy_threshold(self):
        s = replace(self.s, fast_blink=True)
        self.assertEqual(self.eyes(f(0.8), 0, s), (0, 1))
        self.assertEqual(self.eyes(f(0.40), 0.016, s), (0, 1))
        self.assertEqual(self.eyes(f(), 0.032, s), (1, 1))

    def test_bilateral_full_blink_holds_even_when_samples_differ(self):
        self.assertEqual(self.eyes(f(0.92, 0.91), 0), (0, 0))
        self.assertEqual(self.eyes(f(0.49, 0.58), 0.016), (0, 0))
        self.assertEqual(self.eyes(f(0.04, 0.49), 0.032), (0.96, 0))
        self.assertEqual(self.eyes(f(), 0.048), (1, 1))

    def test_clear_reopen_and_fast_alternating_winks_at_default_smoothing(self):
        s = Settings()
        self.eyes(f(), 0, s)
        self.assertEqual(self.eyes(f(0.62), 0.016, s), (0, 1))
        self.assertEqual(self.eyes(f(0, 0.62), 0.032, s), (1, 0))
        self.assertEqual(self.eyes(f(), 0.048, s), (1, 1))

    def test_partial_bilateral_and_smiling_squint_remain_analog(self):
        self.assertEqual(self.eyes(f(0.5, 0.5), 0), (0.5, 0.5))
        out = self.eyes(f(0.58, 0.15, EyeSquintLeft=0.8, CheekSquintLeft=0.8, MouthSmileLeft=0.9), 0.016)
        self.assertGreater(out[0], 0.5)
        self.assertGreater(out[1], 0.5)

    def test_calibration_and_swap_are_applied_before_comparison(self):
        s = replace(self.s, blink_zero=(0.2, 0.4), blink_closed=(0.7, 0.9), swap_eyes=True)
        self.assertEqual(self.eyes(f(0.50, 0.4), 0, s), (1, 0))
        self.assertEqual(self.eyes(f(0.43, 0.4), 0.016, s), (1, 0))
        self.assertEqual(self.eyes(f(0.2, 0.4), 0.032, s), (1, 1))

    def test_hidden_eye_is_neither_wink_evidence_nor_updated(self):
        self.assertEqual(self.eyes(f(0.6), 0), (0, 1))
        out = self.eyes(f(0, 0.60, yaw=35), 0.016)
        self.assertEqual(out[0], 0)
        self.assertAlmostEqual(out[1], 0.4)
        self.assertEqual(self.eyes(f(0, 0, yaw=35), 0.032), (0, 1))
        self.assertEqual(self.eyes(f(), 0.048), (1, 1))

    def test_disabled_uses_original_analog_mapping(self):
        s = replace(self.s, stable_eyelids=False)
        self.assertEqual(self.eyes(f(0.6), 0, s), (0.4, 1))
        self.assertEqual(self.eyes(f(0.48), 0.016, s), (0.52, 1))
        self.assertEqual(self.eyes(f(0.9), 0.032, s), (0, 1))
        self.assertEqual(self.eyes(f(0.48), 0.048, s), (0.52, 1))

    def test_reset_and_live_toggle_clear_new_latch(self):
        self.eyes(f(0.6), 0)
        self.assertEqual(self.eyes(f(0.48), 0.016, replace(self.s, stable_eyelids=False)), (0.52, 1))
        self.assertEqual(self.eyes(f(0.48), 0.032), (0.52, 1))
        self.eyes(f(0.6), 0.048)
        self.m.reset()
        self.assertEqual(self.eyes(f(0.48), 0.064), (0.52, 1))

    def test_sync_always_retains_previous_semantics(self):
        s = replace(self.s, blink_sync="always")
        self.assertEqual(self.eyes(f(0.6), 0, s), (0.7, 0.7))
        self.assertEqual(self.eyes(f(1), 0.016, s), (0.5, 0.5))

    def test_custom_smoothing_not_bypassed(self):
        s = replace(self.s, blink_smoothing_ms=100)
        self.eyes(f(), 0, s)
        self.assertGreater(self.eyes(f(0.6), 0.016, s)[0], 0.8)
        self.assertGreater(self.eyes(f(0.5), 0.032, s)[0], 0.7)

    def test_checkpoint_mid_wink_and_settings_persistence(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Storage(Path(tmp))
            store.save_settings(replace(self.s, stable_eyelids=False))
            self.assertFalse(store.load_settings().stable_eyelids)
            with self.assertRaises(ValueError):
                replace(self.s, stable_eyelids="yes").validate()
            t = time.monotonic()
            self.eyes(f(0.6), t - 0.016)
            path = Path(tmp) / "trace.jsonl"
            capture = MappingCapture(path)
            for i, fr in enumerate((f(0.49), f(0.42), f(), f(0, 0.61))):
                now = t + i * 0.016
                ctx = capture.before(self.m, self.s, fr, now, now)
                out = self.m.map(fr, self.s, now)
                capture.after(ctx, self.s, fr.values, out, 0.1)
            capture.close()
            self.assertEqual(evaluate(path, self.s)["baseline_max_error"], 0)
