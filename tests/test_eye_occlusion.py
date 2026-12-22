import math
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path

from bridge import FaceFrame, Mapper, Settings, Storage
from mapping_lab import MappingCapture, evaluate


def frame(yaw=0, left=0, right=0, **values):
    return FaceFrame(
        "test",
        "test",
        dict(HeadYaw=math.radians(yaw), EyeBlinkLeft=left, EyeBlinkRight=right, **values),
        "test",
        1,
    )


class OcclusionTests(unittest.TestCase):
    def setUp(self):
        self.s = Settings(smoothing_ms=0, blink_smoothing_ms=0, blink_gain=1)
        self.m = Mapper()

    def eyes(self, f, t, s=None):
        x = self.m.map(f, s or self.s, t)
        return x["EyeOpenLeft"], x["EyeOpenRight"]

    def test_hidden_open_eye_does_not_copy_visible_closed_eye(self):
        self.assertEqual(self.eyes(frame(right=1), 0), (1, 0))
        self.assertEqual(self.eyes(frame(35, left=1, right=0.55), 0.02), (1, 0))
        self.assertEqual(self.eyes(frame(38, left=1, right=0), 0.04), (1, 1))

    def test_hidden_closed_eye_does_not_copy_visible_open_eye(self):
        self.assertEqual(self.eyes(frame(left=1), 0), (0, 1))
        self.assertEqual(self.eyes(frame(35, left=0, right=0), 0.02), (0, 1))
        self.assertEqual(self.eyes(frame(35, left=0, right=1), 0.04), (0, 0))
        self.assertEqual(self.eyes(frame(0), 0.06), (1, 1))

    def test_both_closed_remain_closed_during_left_and_right_turns(self):
        for sign in (-1, 1):
            self.m.reset()
            self.eyes(frame(left=1, right=1), 0)
            self.assertEqual(self.eyes(frame(sign * 15, left=0.58, right=0.62), 0.02), (0, 0))
            hidden_left = sign == 1
            for i in range(1, 20):
                # Hidden channel spuriously opens; visible channel fluctuates.
                f = frame(
                    sign * 40,
                    left=0 if hidden_left else 0.45 + i % 3 * 0.1,
                    right=0.45 + i % 3 * 0.1 if hidden_left else 0,
                )
                self.assertEqual(self.eyes(f, 0.02 + i * 0.02), (0, 0))
            self.assertEqual(self.eyes(frame(), 0.5), (1, 1))

    def test_yaw_hysteresis_and_partial_state(self):
        self.eyes(frame(left=0.4), 0)
        self.assertAlmostEqual(self.eyes(frame(26, left=0), 0.02)[0], 0.6)
        self.assertAlmostEqual(self.eyes(frame(22, left=1), 0.04)[0], 0.6)
        self.assertAlmostEqual(self.eyes(frame(17, left=0), 0.06)[0], 1)

    def test_reverse_and_swap_are_independent_of_model_yaw_inversion(self):
        for reverse, swap in ((False, False), (False, True), (True, False), (True, True)):
            self.m.reset()
            s = replace(
                self.s,
                reverse_occlusion_side=reverse,
                swap_eyes=swap,
                invert_x=True,
                head_gain=0.1,
                yaw_offset=-30,
            )
            self.eyes(frame(left=1, right=1), 0, s)
            output = self.eyes(frame(40), 0.02, s)
            self.assertEqual(output, (0, 1) if reverse == swap else (1, 0))

    def test_landscape_uses_physical_camera_axis(self):
        s = replace(self.s, phone_orientation="landscape_left")
        self.eyes(frame(left=1), 0, s)
        self.assertEqual(self.eyes(frame(0, HeadPitch=math.radians(40)), 0.02, s), (0, 1))

    def test_old_turn_sync_only_when_hold_disabled(self):
        s = replace(self.s, blink_sync="when_turning")
        self.eyes(frame(left=1, right=1), 0, s)
        self.assertEqual(self.eyes(frame(35, right=0.6), 0.02, s), (0, 0))
        self.m.reset()
        s = replace(s, eye_occlusion_hold=False)
        self.assertEqual(self.eyes(frame(35, left=1), 0, s), (1, 1))

    def test_freezes_gaze_and_advanced_squint(self):
        s = replace(self.s, advanced_mode=True)
        a = self.m.map(frame(EyeLookOutLeft=0.2, EyeSquintLeft=0.2, CheekSquintLeft=0.3), s, 0)
        b = self.m.map(
            frame(35, EyeLookOutLeft=0.9, EyeSquintLeft=0.8, CheekSquintLeft=0.9, EyeLookOutRight=0.4),
            s,
            0.02,
        )
        for key in ("EyeOpenLeft", "EyeLeftX", "EyeLeftY", "EyeSmileLeft", "EyeSquintL", "Eye_Squint_L"):
            self.assertEqual(a[key], b[key], key)
        self.assertAlmostEqual(b["EyeRightX"], -0.4)

    def test_reset_and_first_frame_turned_do_not_reuse_stale_state(self):
        self.eyes(frame(left=1), 0)
        self.eyes(frame(35), 0.02)
        self.m.reset()
        self.assertEqual(self.eyes(frame(35), 0.04), (1, 1))
        self.assertEqual(self.eyes(frame(), 0.06), (1, 1))
        self.assertEqual(self.eyes(frame(35, left=1), 0.08), (1, 1))

    def test_confirmed_close_before_turn_even_with_smoothing(self):
        s = replace(self.s, blink_smoothing_ms=40)
        self.eyes(frame(), 0, s)
        a = self.eyes(frame(left=1, right=1), 0.01, s)
        self.assertGreater(a[0], 0)
        self.assertEqual(self.eyes(frame(35, right=0.6), 0.02, s), (0, 0))

    def test_mid_occlusion_capture_replays_exactly(self):
        with tempfile.TemporaryDirectory() as d:
            t = time.monotonic()
            path = Path(d) / "trace.jsonl"
            self.eyes(frame(left=1, right=1), t - 0.04)
            self.eyes(frame(35, right=0.6), t - 0.02)
            c = MappingCapture(path)
            for i, f in enumerate((frame(35, right=0.5), frame(35), frame(0))):
                now = t + i * 0.02
                ctx = c.before(self.m, self.s, f, now, now)
                out = self.m.map(f, self.s, now)
                c.after(ctx, self.s, f.values, out, 0.1)
            c.close()
            self.assertEqual(evaluate(path, self.s)["baseline_max_error"], 0)

    def test_setting_persistence(self):
        with tempfile.TemporaryDirectory() as d:
            storage = Storage(Path(d))
            s = replace(self.s, eye_hold_angle=33, reverse_occlusion_side=True)
            storage.save_settings(s)
            loaded = storage.load_settings()
            self.assertEqual(
                (loaded.eye_hold_angle, loaded.reverse_occlusion_side, loaded.eye_occlusion_hold),
                (33, True, True),
            )
        for s in (replace(self.s, eye_hold_angle=5), replace(self.s, eye_occlusion_hold="yes")):
            with self.assertRaises(ValueError):
                s.validate()
