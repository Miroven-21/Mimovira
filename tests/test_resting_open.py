import unittest

from bridge import FaceFrame, Mapper, Settings


def sample(wide, blink=0, right=None):
    return FaceFrame(
        "",
        "",
        dict(
            EyeWideLeft=wide,
            EyeWideRight=wide if right is None else right,
            EyeBlinkLeft=blink,
            EyeBlinkRight=blink,
        ),
        "test",
        1,
    )


class RestingTests(unittest.TestCase):
    def test_range(self):
        s = Settings(resting_open=0.6)
        levels = [Mapper().map(sample(w), s, 1)["EyeOpenLeft"] for w in (0, 0.04, 0.25, 0.45, 1)]
        self.assertEqual(levels, [0.6, 0.6, 0.8, 1, 1])
        self.assertEqual(Mapper().map(sample(0), Settings(), 1)["EyeOpenLeft"], 1)

    def test_blink_reopens_to_rest(self):
        s = Settings(resting_open=0.6, animated_blinks=True, fast_blink=True, blink_sync="always")
        m = Mapper()
        out = [m.map(sample(0, float(i == 1)), s, i / 60)["EyeOpenLeft"] for i in range(40)]
        self.assertEqual(min(out), 0)
        self.assertAlmostEqual(out[-1], 0.6)
        self.assertLessEqual(max(out), 0.600001)

    def test_swapped(self):
        s = Settings(resting_open=0.6, swap_eyes=True, blink_sync="never")
        r = Mapper().map(sample(0.6, right=0), s, 1)
        self.assertEqual((r["EyeOpenLeft"], r["EyeOpenRight"]), (0.6, 1))
