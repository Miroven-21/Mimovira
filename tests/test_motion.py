import unittest
from dataclasses import replace

from bridge import FaceFrame, Mapper, Settings
from motion import MotionFilter, deadzone, recovery_blend


class MotionTests(unittest.TestCase):
    def test_filter_step(self):
        f = MotionFilter()
        f.apply("FaceAngleX", 0, None, None, 0.15)
        y = f.apply("FaceAngleX", 20, 0, 1 / 60, 0.15)
        self.assertGreater(y, 8)
        self.assertLessEqual(y, 20)

    def test_filter_small_noise(self):
        f = MotionFilter()
        f.apply("EyeLeftX", 0, None, None, 0.15)
        self.assertLess(f.apply("EyeLeftX", 0.005, 0, 1 / 60, 0.15), 0.001)

    def test_deadzone(self):
        self.assertEqual(deadzone(0.03, 0.05), 0)
        self.assertAlmostEqual(deadzone(-1, 0.05), -1)

    def test_recovery(self):
        a = {"FaceAngleX": 0, "EyeOpenLeft": 1}
        b = {"FaceAngleX": 20, "EyeOpenLeft": 0}
        self.assertEqual(recovery_blend(a, b, 0.1, 0.2), {"FaceAngleX": 10, "EyeOpenLeft": 0})
        self.assertEqual(recovery_blend(a, b, 0.2, 0.2), b)

    def test_independent_blink_and_swap(self):
        m = Mapper()
        s = Settings(advanced_filter=True, fast_blink=True, swap_eyes=True)
        v = m.map(FaceFrame("a", "b", {"EyeBlinkLeft": 1, "CheekSquintLeft": 0.7}, "test", 1), s, 1)
        self.assertEqual(v["EyeOpenRight"], 0)
        self.assertEqual(v["EyeOpenLeft"], 1)
        self.assertAlmostEqual(v["EyeSmileRight"], 0.7)

    def test_body_opt_in(self):
        f = FaceFrame("a", "b", {"HeadYaw": 0.3}, "test", 1)
        self.assertNotIn("BodyAngleX", Mapper().map(f, Settings(), 1))
        v = Mapper().map(f, Settings(body_follow=0.3), 1)
        self.assertAlmostEqual(v["BodyAngleX"], v["FaceAngleX"] * 0.3)

    def test_limits(self):
        for name, val in [("gaze_deadzone", 1), ("recovery_ms", 501), ("body_follow", 2)]:
            with self.assertRaises(ValueError):
                replace(Settings(), **{name: val}).validate()
