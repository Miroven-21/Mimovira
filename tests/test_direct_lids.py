import unittest
from dataclasses import replace

from bridge import Mapper, Settings
from calibration import apply_calibration
from tests.test_bridge import frame


class DirectLids(unittest.TestCase):
    def setUp(self):
        self.s = replace(
            Settings.desktop(),
            resting_open=0.42,
            blink_sync="always",
            stable_eyelids=False,
            fast_blink=False,
            blink_gain=1,
            blink_threshold=0.54,
            down_blink_assist=0.0,
            blink_zero=(0.09, 0.09),
            blink_closed=(0.95, 0.95),
        )

    def test_sweep_both_directions(self):
        for rate in (30, 60, 120):
            mapper = Mapper()
            sequence = [0.09, 0.3, 0.48, 0.55, 0.56, 0.65, 0.75, 0.96]
            heights = []
            for i, value in enumerate(sequence + sequence[-2::-1]):
                f = frame(dict(EyeBlinkLeft=value, EyeBlinkRight=value))
                for j in range(rate // 2):
                    v = mapper.map(f, self.s, i / 2 + j / rate)
                heights.append(v["EyeOpenLeft"])
                self.assertEqual(v["EyeOpenLeft"], v["EyeOpenRight"])
            self.assertEqual(heights[7], 0)
            self.assertTrue(all(a > b for a, b in zip(heights[:7], heights[1:8])))
            self.assertTrue(all(a < b for a, b in zip(heights[7:], heights[8:])))
            for a, b in zip(heights, reversed(heights)):
                self.assertAlmostEqual(a, b, delta=0.009)

    def test_squint_when_phone_blink_reading_is_flat(self):
        s = replace(self.s, blink_sync="never")
        values = []
        for amount in (0, 0.2, 0.45, 0.7, 1):
            out = Mapper().map(
                frame(dict(EyeBlinkLeft=0.09, EyeSquintLeft=amount, EyeBlinkRight=0.09)), s, 0
            )
            values.append(out["EyeOpenLeft"])
            self.assertEqual(out["EyeOpenRight"], 0.42)
        self.assertTrue(all(a > b for a, b in zip(values, values[1:])))

    def test_recalibration_does_not_restore_fast_blink(self):
        s = apply_calibration(self.s, dict(jaw_low=0.1, jaw_high=0.85))
        self.assertFalse(s.fast_blink)
        self.assertFalse(s.stable_eyelids)
        self.assertEqual(s.resting_open, 0.42)
