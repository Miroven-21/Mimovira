import unittest
from dataclasses import replace

from advanced import register
from bridge import FaceFrame, Mapper, Settings
from motion import MotionFilter, apply_face, face_recovery
from mouth_engine import ARTICULATION_RANGES


def frame(**v):
    return FaceFrame("d", "s", v, "test", 1)


class FaceV2Tests(unittest.TestCase):
    def test_eyes_unchanged(self):
        a, b = Mapper(), Mapper()
        s = Settings(studio_motion=True, animated_blinks=True, advanced_mode=True, mouth_engine=True)
        for i in range(60):
            f = frame(EyeBlinkLeft=(i % 10) / 9, EyeLookInLeft=0.3, JawOpen=0.4, MouthSmileLeft=0.2)
            x = a.map(f, s, i / 60)
            y = b.map(f, replace(s, face_motion_v2=True, articulation_v2=True), i / 60)
            self.assertEqual(
                {k: v for k, v in x.items() if k.startswith("Eye")},
                {k: v for k, v in y.items() if k.startswith("Eye")},
            )

    def test_rest_and_fast(self):
        dt = 1 / 60
        slow = apply_face(MotionFilter(), "BrowLeftY", 0.501, 0.5, dt, 0.065, 1)
        fast = apply_face(MotionFilter(), "BrowLeftY", 1, 0.5, dt, 0.065, 1)
        self.assertLess(slow - 0.5, 0.001 * 0.25)
        self.assertGreater(fast - 0.5, 0.5 * 0.25)

    def test_articulation(self):
        s = Settings(mouth_engine=True, articulation_v2=True, advanced_mode=True, mouth_smoothing_ms=0)
        v = Mapper().map(frame(JawOpen=0.8, MouthClose=1, MouthSmileLeft=0.8, JawRight=0.7), s, 0)
        self.assertEqual(v["MouthOpen"], 0)
        self.assertEqual(v["LLFSmileLeft"], 0.8)
        self.assertEqual(v["LLFSmileRight"], 0)
        self.assertAlmostEqual(v["LLFJawX"], 0.7)
        for k, (lo, hi) in ARTICULATION_RANGES.items():
            self.assertTrue(lo <= v[k] <= hi)

    def test_vowel_gain(self):
        s = Settings(mouth_engine=True, articulation_v2=True, advanced_mode=True)
        f = frame(JawOpen=0.65, MouthFunnel=0.8)
        a = Mapper().map(f, s, 0)
        b = Mapper().map(f, replace(s, vowel_o_gain=0.25), 0)
        self.assertGreater(a["LLFMouthO"], b["LLFMouthO"])

    def test_recovery(self):
        v = {"EyeOpenLeft": 0.2, "EyeLeftX": 0.8, "FaceAngleX": 20, "BrowLeftY": 0.8}
        a = face_recovery(v, 0, 0.1)
        b = face_recovery(v, 0.05, 0.1)
        self.assertEqual(a["EyeOpenLeft"], 0.2)
        self.assertEqual(a["EyeLeftX"], 0.8)
        self.assertEqual(a["FaceAngleX"], 0)
        self.assertEqual(b["FaceAngleX"], 10)
        self.assertEqual(face_recovery(v, 0.1, 0.1), v)

    def test_registration(self):
        class C:
            def request(self, *args):
                pass

        a = register(C(), {}, lambda x: None, True, False)
        b = register(C(), {}, lambda x: None, True, True)
        self.assertFalse(set(ARTICULATION_RANGES) & set(a))
        self.assertTrue(set(ARTICULATION_RANGES) <= set(b))
