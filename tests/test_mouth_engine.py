import math
import random
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from advanced import register
from bridge import BLENDSHAPES, FaceFrame, Mapper, Settings, Storage
from mapping_lab import MappingCapture, evaluate
from mouth_engine import MOUTH_RANGES


def frame(**v):
    return FaceFrame("d", "s", v, "test", 1)


def mapped(settings=None, **v):
    return Mapper().map(
        frame(**v),
        settings
        or Settings(mouth_engine=True, advanced_mode=True, smoothing_ms=0, mouth_smoothing_ms=0),
        1,
    )


class MouthEngineTests(unittest.TestCase):
    def test_sealed_open_jaw(self):
        self.assertEqual(mapped(JawOpen=0.8, MouthClose=1)["MouthOpen"], 0)

    def test_pressure_alone_does_not_seal(self):
        self.assertGreater(mapped(JawOpen=0.65, MouthPressLeft=1, MouthPressRight=1)["MouthOpen"], 0.9)

    def test_neutral_and_pout(self):
        for raw in ({}, {"MouthPucker": 0.9}, {"CheekPuff": 0.9}):
            v = mapped(**raw)
            self.assertEqual(v["MouthOpen"], 0)
            self.assertTrue(
                all(v[k] == 0 for k in MOUTH_RANGES if k.startswith("LLFMouth") and len(k) == 9)
            )
        self.assertLess(mapped(MouthPucker=0.9)["MouthSmile"], -0.4)
        self.assertEqual(mapped(CheekPuff=0.9)["CheekPuff"], 1)

    def test_shape_weights(self):
        for key, raw in [
            ("A", {"JawOpen": 0.85}),
            ("I", {"JawOpen": 0.25, "MouthStretchLeft": 0.9, "MouthStretchRight": 0.9}),
            ("U", {"JawOpen": 0.25, "MouthPucker": 1}),
            ("E", {"JawOpen": 0.85, "MouthStretchLeft": 0.9, "MouthStretchRight": 0.9}),
            ("O", {"JawOpen": 0.85, "MouthFunnel": 0.95}),
        ]:
            out = mapped(**raw)
            weights = {x: out["LLFMouth" + x] for x in "AIUEO"}
            self.assertEqual(max(weights, key=weights.get), key)
            self.assertGreater(weights[key], 0.5)
            self.assertLessEqual(sum(weights.values()), 1.00000001)

    def test_standard_round_and_spread(self):
        s = Settings(mouth_engine=True, mouth_smoothing_ms=0)
        self.assertLess(mapped(s, JawOpen=0.5, MouthFunnel=0.9)["MouthSmile"], -0.4)
        self.assertGreater(
            mapped(s, JawOpen=0.5, MouthStretchLeft=0.9, MouthStretchRight=0.9)["MouthSmile"], 0.4
        )
        self.assertNotIn("LLFMouthO", mapped(s, JawOpen=0.5, MouthFunnel=0.9))

    def test_frown_and_smile(self):
        self.assertLess(
            mapped(
                JawOpen=0.5, MouthStretchLeft=1, MouthStretchRight=1, MouthFrownLeft=1, MouthFrownRight=1
            )["MouthSmile"],
            0,
        )
        self.assertGreater(
            mapped(JawOpen=0.5, MouthSmileLeft=1, MouthSmileRight=1, MouthFunnel=0.8)["MouthSmile"], 0.9
        )

    def test_jaw_side_and_tongue(self):
        s = Settings(mouth_engine=True, advanced_mode=True, tongue_gain=2)
        v = mapped(s, JawRight=0.7, JawLeft=0.2, JawForward=0.6, TongueOut=0.4)
        self.assertAlmostEqual(v["LLFJawX"], 0.5)
        self.assertEqual(v["LLFJawForward"], 0.6)
        self.assertEqual(v["TongueOut"], 0.8)

    def test_no_changes_to_eye_or_head(self):
        rng = random.Random(42)
        a = Mapper()
        b = Mapper()
        s = Settings(advanced_mode=True, advanced_filter=True, fast_blink=True)
        for i in range(100):
            f = frame(**{k: rng.random() for k in BLENDSHAPES})
            x = a.map(f, s, i / 60)
            y = b.map(f, replace(s, mouth_engine=True), i / 60)
            self.assertEqual(
                {k: v for k, v in x.items() if k.startswith(("Eye", "FaceAngle", "Brow"))},
                {k: v for k, v in y.items() if k.startswith(("Eye", "FaceAngle", "Brow"))},
            )

    def test_new_settings_disabled_is_legacy(self):
        s = Settings(advanced_mode=True)
        f = dict(JawOpen=0.5, MouthFunnel=0.9, TongueOut=0.4)
        self.assertEqual(
            mapped(s, **f),
            mapped(
                replace(
                    s, lip_seal_assist=0, vowel_shape_assist=0, tongue_gain=3, mouth_smoothing_ms=100
                ),
                **f,
            ),
        )

    def test_smoothing_independent(self):
        s = Settings(mouth_engine=True, smoothing_ms=200, mouth_smoothing_ms=0)
        m = Mapper()
        m.map(frame(), s, 0)
        v = m.map(frame(JawOpen=0.8, HeadYaw=0.5), s, 0.016)
        self.assertEqual(v["MouthOpen"], 1)
        self.assertLess(v["FaceAngleX"], 5)

    def test_bounded_random(self):
        rng = random.Random(1)
        for _ in range(100):
            v = mapped(**{k: rng.uniform(-5, 5) for k in BLENDSHAPES})
            for k, (lo, hi) in MOUTH_RANGES.items():
                self.assertTrue(math.isfinite(v[k]) and lo <= v[k] <= hi)

    def test_registration_is_opt_in_and_preserves_other_plugins(self):
        class Client:
            def __init__(self):
                self.calls = []

            def request(self, k, d):
                self.calls.append(d["parameterName"])

        data = {"customParameters": [dict(name="LLFMouthA", min=0, max=1, addedBy="Other")]}
        c = Client()
        a = register(c, data, lambda _: None)
        self.assertFalse(set(a) & set(MOUTH_RANGES))
        c = Client()
        b = register(c, data, lambda _: None, mouth_engine=True)
        self.assertNotIn("LLFMouthA", b)
        self.assertIn("LLFMouthO", b)
        self.assertNotIn("LLFMouthA", c.calls)

    def test_storage_and_invalid_options(self):
        with tempfile.TemporaryDirectory() as d:
            store = Storage(Path(d))
            (Path(d) / "settings.json").write_text("{}")
            self.assertFalse(store.load_settings().mouth_engine)
            s = Settings(mouth_engine=True, tongue_gain=1.7, mouth_smoothing_ms=18)
            store.save_settings(s)
            self.assertEqual(store.load_settings().tongue_gain, 1.7)
            self.assertTrue(store.load_settings().mouth_engine)
        for kw in (
            {"mouth_engine": "yes"},
            {"lip_seal_assist": 1.1},
            {"vowel_shape_assist": -1},
            {"mouth_smoothing_ms": 121},
            {"tongue_gain": 0},
        ):
            with self.assertRaises(ValueError):
                replace(Settings(), **kw).validate()

    def test_lab_replay(self):
        import time

        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "mouth.jsonl"
            c = MappingCapture(path)
            m = Mapper()
            s = Settings(mouth_engine=True, advanced_mode=True, advanced_filter=True)
            t = time.monotonic()
            for i in range(10):
                f = frame(JawOpen=i / 10, MouthFunnel=0.8)
                now = t + i * 0.016
                ctx = c.before(m, s, f, now, now)
                out = m.map(f, s, now)
                c.after(ctx, s, f.values, out, 0.1)
            c.close()
            self.assertEqual(evaluate(path, s)["baseline_max_error"], 0)
