import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from bridge import FaceFrame, Mapper, Settings, Storage


class MouthPuffTests(unittest.TestCase):
    def values(self, settings=None, **raw):
        return Mapper().map(FaceFrame("test", "test", raw, "test", 1), settings or Settings(), 1)

    def test_weak_puff_amplified(self):
        self.assertGreater(self.values(CheekPuff=0.35)["CheekPuff"], 0.6)

    def test_idle_deadzone(self):
        self.assertEqual(self.values(CheekPuff=0.02)["CheekPuff"], 0)
        self.assertEqual(self.values(CheekPuff=0.02)["MouthSmile"], 0)

    def test_saturation(self):
        self.assertEqual(self.values(CheekPuff=0.9)["CheekPuff"], 1)

    def test_pucker_not_fake_cheek_puff(self):
        v = self.values(MouthPucker=0.8)
        self.assertLess(v["MouthSmile"], -0.4)
        self.assertEqual(v["CheekPuff"], 0)
        self.assertEqual(v["MouthOpen"], 0)

    def test_puff_form(self):
        self.assertLess(self.values(CheekPuff=0.6)["MouthSmile"], -0.5)

    def test_open_speech(self):
        v = self.values(JawOpen=0.5, MouthPucker=0.8, MouthFunnel=0.7)
        self.assertEqual(v["MouthSmile"], 0)
        self.assertEqual(v["MouthOpen"], 0.75)

    def test_funnel_alone(self):
        self.assertEqual(self.values(MouthFunnel=0.9)["MouthSmile"], 0)

    def test_strong_smile(self):
        self.assertAlmostEqual(
            self.values(MouthSmileLeft=0.7, MouthSmileRight=0.7, MouthPucker=0.7)["MouthSmile"], 0.7
        )

    def test_tongue(self):
        self.assertEqual(self.values(TongueOut=1, MouthPucker=0.7)["MouthSmile"], 0)

    def test_disable(self):
        v = self.values(
            Settings(pout_assist=0, cheek_puff_gain=1, cheek_puff_deadzone=0),
            CheekPuff=0.35,
            MouthPucker=0.8,
        )
        self.assertAlmostEqual(v["CheekPuff"], 0.35)
        self.assertEqual(v["MouthSmile"], 0)

    def test_advanced_keeps_pucker(self):
        v = self.values(Settings(advanced_mode=True), MouthPucker=0.8, CheekPuff=0.6)
        self.assertEqual(v["MouthPucker"], -0.8)
        self.assertEqual(v["CheekPuff"], 1)

    def test_eye_mapping_independent(self):
        a = self.values(EyeBlinkLeft=0.9)
        b = self.values(EyeBlinkLeft=0.9, CheekPuff=0.6, MouthPucker=0.8)
        self.assertEqual(
            {k: v for k, v in a.items() if k.startswith("Eye")},
            {k: v for k, v in b.items() if k.startswith("Eye")},
        )

    def test_persistence_and_validation(self):
        with TemporaryDirectory() as d:
            store = Storage(Path(d))
            s = Settings(pout_assist=0.3, cheek_puff_gain=3, cheek_puff_deadzone=0.07)
            store.save_settings(s)
            loaded = store.load_settings()
            self.assertEqual(
                (loaded.pout_assist, loaded.cheek_puff_gain, loaded.cheek_puff_deadzone), (0.3, 3, 0.07)
            )
        for kw in ({"pout_assist": 1.1}, {"cheek_puff_gain": 6}, {"cheek_puff_deadzone": 1}):
            with self.assertRaises(ValueError):
                replace(Settings(), **kw).validate()
