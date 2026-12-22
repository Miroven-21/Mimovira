import json
import math
import unittest
from dataclasses import replace

from bridge import Mapper, Settings
from mapping_lab import checkpoint, restore
from tests.test_eye_occlusion import frame


class TurnLidTests(unittest.TestCase):
    def setUp(self):
        self.s = replace(
            Settings.desktop(),
            resting_open=0.42,
            blink_gain=1.0,
            blink_sync="always",
            blink_zero=(0.09, 0.09),
            blink_closed=(0.95, 0.95),
            blink_threshold=0.54,
            stable_eyelids=False,
            fast_blink=False,
            down_blink_assist=0.0,
            eye_occlusion_hold=False,
            swap_eyes=True,
            blink_smoothing_ms=26,
            blink_close_ms=70,
            blink_open_ms=125,
        )

    def observe(self, mapper, settings, sample, start=0, rate=60):
        poses = []
        for i in range(rate // 2):
            out = mapper.map(sample, settings, start + i / rate)
            self.assertEqual(out["EyeOpenLeft"], out["EyeOpenRight"])
            poses.append(out["EyeOpenLeft"])
        return poses

    def test_visible_weak_blink_and_reopen(self):
        for fps in (30, 60, 120):
            for sign in (1, -1):
                mapper = Mapper()

                def profile(near, far):
                    left, right = (far, near) if sign == 1 else (near, far)
                    return frame(40 * sign, left, right)

                self.observe(mapper, self.s, profile(0.09, 0.09), 0, fps)
                close = self.observe(mapper, self.s, profile(0.59, 0.09), 0.5, fps)
                self.assertGreater(close[0], 0)
                self.assertEqual(close[-1], 0)
                noise = self.observe(mapper, self.s, profile(0.46, 0.09), 1, fps)
                self.assertEqual(max(noise), 0)
                reopen = self.observe(mapper, self.s, profile(0.09, 0.96), 1.5, fps)
                self.assertAlmostEqual(reopen[-1], 0.42, delta=0.005)

    def test_direction_swap_and_roll_correction(self):
        for swap in (False, True):
            for reverse in (False, True):
                for mode, sign in [
                    ("portrait", 1),
                    ("upside_down", -1),
                    ("landscape_left", 1),
                    ("landscape_right", -1),
                ]:
                    s = replace(
                        self.s,
                        swap_eyes=swap,
                        reverse_occlusion_side=reverse,
                        phone_orientation=mode,
                        invert_x=True,
                        yaw_offset=-20,
                        head_gain=0.1,
                    )
                    f = frame(
                        0 if "landscape" in mode else 40 * sign,
                        0.60 if reverse else 0.09,
                        0.09 if reverse else 0.60,
                        HeadPitch=math.radians(sign * 40)
                        if "landscape" in mode
                        else 0.0,
                    )
                    self.assertEqual(Mapper().map(f, s, 0)["EyeOpenLeft"], 0.0)

    def test_front_keeps_analog_range(self):
        mapper = Mapper()
        for i, angle in enumerate((0, 14, -14, 40, -40, 0)):
            vals = self.observe(mapper, self.s, frame(angle, 0.58, 0.58), i / 2)
            if abs(angle) < 18:
                self.assertAlmostEqual(
                    vals[-1], 0.42 * (1 - (0.58 - 0.09) / 0.86), delta=0.005
                )
            else:
                self.assertEqual(vals[-1], 0.0)

    def test_turning_alone_is_not_a_blink(self):
        mapper = Mapper()
        for i in range(110):
            yaw = 45 * math.sin(i / 15)
            out = mapper.map(frame(yaw, 0.09, 0.09), self.s, i / 60)
            self.assertAlmostEqual(out["EyeOpenLeft"], 0.42)

    def test_never_sync_retains_independent_lids(self):
        s = replace(self.s, blink_sync="never")
        out = Mapper().map(frame(40, 0.09, 0.59), s, 0)
        self.assertGreater(out["EyeOpenLeft"], 0.0)
        self.assertLess(out["EyeOpenLeft"], out["EyeOpenRight"])

    def test_replay_and_reset(self):
        m = Mapper()
        self.observe(m, self.s, frame(40, 0.09, 0.60))
        restored = Mapper()
        restore(restored, json.loads(json.dumps(checkpoint(m))))
        self.assertEqual(
            restored.map(frame(40, 0.09, 0.46), self.s, 0.5)["EyeOpenLeft"], 0.0
        )
        restored.reset()
        self.assertGreater(
            restored.map(frame(40, 0.09, 0.46), self.s, 0.5)["EyeOpenLeft"], 0.0
        )
