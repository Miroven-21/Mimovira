import json
import math
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from bridge import FaceFrame, Mapper, Settings, Storage
from mapping_lab import checkpoint, restore


def frame(left=0.0, right=0.0, yaw=0.0):
    return FaceFrame(
        "", "", {"EyeBlinkLeft": left, "EyeBlinkRight": right, "HeadYaw": math.radians(yaw)}, "test", 1
    )


class AnimatedLidTests(unittest.TestCase):
    def setUp(self):
        self.s = Settings(animated_blinks=True, blink_smoothing_ms=30)
        self.m = Mapper()

    def eye(self, t, left=0.0, right=0.0, yaw=0.0, s=None):
        out = self.m.map(frame(left, right, yaw), s or self.s, t)
        return out["EyeOpenLeft"], out["EyeOpenRight"]

    def test_one_sample_blink_finishes_at_each_frame_rate(self):
        for fps in (30, 60, 120):
            self.m.reset()
            self.eye(0)
            samples = [self.eye(i / fps, 1.0 if i == 1 else 0.0) for i in range(1, int(0.5 * fps))]
            left, right = zip(*samples)
            self.assertEqual(min(left), 0.0)
            self.assertTrue(any(0 < x < 0.95 for x in left[: int(0.12 * fps)]))
            self.assertTrue(all(x == 1 for x in right))
            low = left.index(0.0)
            self.assertTrue(all(a >= b for a, b in zip(left[:low], left[1 : low + 1])))
            self.assertTrue(all(a <= b for a, b in zip(left[low:], left[low + 1 :])))
            self.assertEqual(left[-1], 1.0)

    def test_sustained_closure_and_noisy_wink(self):
        self.eye(0)
        for i in range(1, 20):
            out = self.eye(i / 60, 0.95 if i == 1 else 0.48)
        self.assertEqual(out, (0.0, 1.0))
        self.assertEqual(self.eye(20 / 60), (0.0, 1.0))
        self.assertTrue(0 < self.eye(22 / 60)[0] < 1.0)
        self.assertEqual(self.eye(30 / 60), (1.0, 1.0))

    def test_occluded_eye_freezes_visible_pose(self):
        self.eye(0)
        self.eye(0.016, 1.0)
        before = self.eye(0.045, 1.0)[0]
        self.assertTrue(0 < before < 1)
        self.assertEqual(self.eye(0.06, 0.0, 0.0, 35)[0], before)
        self.assertEqual(self.eye(0.08, 0.0, 0.0, 35)[0], before)
        self.assertGreater(self.eye(0.096)[0], before)

    def test_sync_always_animates_both(self):
        s = replace(self.s, blink_sync="always")
        self.eye(0, s=s)
        for i in range(1, 30):
            left, right = self.eye(i / 60, 1.0 if i == 1 else 0.0, s=s)
            self.assertEqual(left, right)
            if i == 5:
                self.assertEqual(left, 0.0)
        self.assertEqual(left, 1.0)

    def test_legacy_mode_and_non_lid_outputs(self):
        legacy = replace(self.s, animated_blinks=False, fast_blink=True)
        animated = replace(legacy, animated_blinks=True)
        a, b = Mapper(), Mapper()
        for t, left in [(0, 0), (0.016, 1), (0.032, 0), (0.05, 0)]:
            f = frame(left, 0, 10)
            x = a.map(f, legacy, t)
            y = b.map(f, animated, t)
            self.assertEqual(
                {k: v for k, v in x.items() if not k.startswith("EyeOpen")},
                {k: v for k, v in y.items() if not k.startswith("EyeOpen")},
            )
            if t == 0.016:
                self.assertEqual(x["EyeOpenLeft"], 0)
                self.assertGreater(y["EyeOpenLeft"], 0)
        self.assertEqual(b.map(frame(), legacy, 0.066)["EyeOpenLeft"], 1)
        self.assertFalse(b.eyelids.lids)

    def test_checkpoint_mid_blink_roundtrip(self):
        self.eye(0)
        self.eye(0.016, 1)
        self.eye(0.032, 1)
        other = Mapper()
        restore(other, json.loads(json.dumps(checkpoint(self.m))))
        for i in range(3, 20):
            f = frame()
            t = i * 0.016
            self.assertEqual(self.m.map(f, self.s, t), other.map(f, self.s, t))

    def test_partial_squint_remains_analog(self):
        self.eye(0)
        for i in range(1, 20):
            out = self.eye(i / 60, 0.4, 0.4)
        self.assertAlmostEqual(out[0], 0.52, delta=0.01)
        self.assertAlmostEqual(out[1], 0.52, delta=0.01)

    def test_settings_defaults_migration_and_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Storage(Path(tmp))
            self.assertTrue(store.load_settings().animated_blinks)
            (Path(tmp) / "settings.json").write_text('{"blink_gain":1.5}')
            self.assertTrue(store.load_settings().animated_blinks)
            store.save_settings(replace(self.s, animated_blinks=False, blink_close_ms=100))
            self.assertFalse(store.load_settings().animated_blinks)
            self.assertEqual(store.load_settings().blink_close_ms, 100)
        for opts in (
            {"blink_close_ms": 0},
            {"blink_open_ms": math.nan},
            {"blink_hold_ms": 101},
            {"animated_blinks": "yes"},
        ):
            with self.assertRaises(ValueError):
                replace(self.s, **opts).validate()
