import unittest

from bridge import BLENDSHAPES, FaceFrame, Settings
from calibration import apply_calibration, summarize


def frames(**values):
    return [
        FaceFrame("test", "test", {**dict.fromkeys(BLENDSHAPES, 0.0), **values}, "test", i)
        for i in range(20)
    ]


class SmartCalibrationTests(unittest.TestCase):
    def test_median_rejects_outlier(self):
        f = frames(EyeBlinkLeft=0.2, EyeBlinkRight=0.3)
        f[0].values["EyeBlinkLeft"] = 1
        self.assertEqual(summarize(f, "neutral")["blink_zero"], (0.2, 0.3))

    def test_complete(self):
        d = {}
        for k, f in [
            ("neutral", frames(EyeBlinkLeft=0.2, EyeBlinkRight=0.3, JawOpen=0.1)),
            ("eyes_closed", frames(EyeBlinkLeft=0.6, EyeBlinkRight=0.7)),
            ("mouth_open", frames(JawOpen=0.5)),
            ("smile", frames(MouthSmileLeft=0.5, MouthSmileRight=0.5)),
            ("brows", frames(BrowInnerUp=0.5)),
        ]:
            d.update(summarize(f, k))
        s = apply_calibration(Settings(pitch_offset=12, invert_x=True), d)
        self.assertEqual(s.jaw_range, (0.1, 0.5))
        self.assertEqual(s.pitch_offset, 12)
        self.assertTrue(s.invert_x)
        self.assertTrue(s.fast_blink)
        self.assertEqual(s.smile_gain, 2)
        self.assertEqual(s.brow_gain, 2)

    def test_short_capture(self):
        with self.assertRaises(ValueError):
            summarize(frames()[:5], "neutral")

    def test_weak_expression(self):
        for kind in ("smile", "brows"):
            with self.assertRaises(ValueError):
                summarize(frames(), kind)

    def test_invalid_range(self):
        with self.assertRaises(ValueError):
            apply_calibration(Settings(), {"jaw_low": 0.4, "jaw_high": 0.42})
