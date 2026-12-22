"""Aperture calibration, saved settings and per-eye output."""

import json
import tempfile
import time
import unittest
from dataclasses import asdict, replace
from pathlib import Path

from bridge import Bridge, Mapper, Storage
from calibration import summarize
from streaming import StreamingStore, apply_profile, decode_settings
from tests.test_bridge import frame


class ApertureTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.storage = Storage(Path(tmp.name))
        self.settings = self.storage.load_settings()

    def test_new_install_and_upgrade(self):
        self.assertEqual(self.settings.resting_open, 0.76)
        old = dict(resting_open=1.0, blink_gain=1.4, blink_zero=[0.11, 0.18])
        path = self.storage.directory / "settings.json"
        path.write_text(json.dumps(old))
        migrated = self.storage.load_settings()
        self.assertEqual(migrated.resting_open, 0.76)
        self.assertEqual(migrated.blink_gain, 1.4)
        self.assertEqual(migrated.blink_zero, [0.11, 0.18])
        self.storage.save_settings(replace(migrated, resting_open=1.0))
        self.assertEqual(self.storage.load_settings().resting_open, 1.0)
        path.write_text(json.dumps(dict(old, resting_open=0.59)))
        self.assertEqual(self.storage.load_settings().resting_open, 0.59)

    def test_profile_and_backup(self):
        old = dict(resting_open=1.0)
        self.assertEqual(decode_settings(old).resting_open, 0.76)
        profiles, _, _ = StreamingStore.validate(
            dict(schema=1, profiles={"model": dict(name="Test", settings=old)})
        )
        self.assertEqual(profiles["model"]["settings"]["resting_open"], 0.76)
        manual = replace(self.settings, resting_open=1.0)
        self.assertEqual(apply_profile(self.settings, asdict(manual)).resting_open, 1.0)
        self.assertEqual(apply_profile(manual, dict(blink_gain=2)).resting_open, 1.0)

    def test_aperture_curve_and_high_gain(self):
        for gain in (0.4, 1.0, 3.0):
            s = replace(self.settings, eye_open_gain=gain, blink_zero=(0.2, 0.2))
            levels = []
            for blink, wide in (
                (1, 0),
                (0.56, 0),
                (0.4, 0),
                (0.28, 0),
                (0.2, 0),
                (0.16, 0),
                (0.12, 0),
                (0.06, 0),
                (0, 0.6),
            ):
                f = frame(dict(EyeBlinkLeft=blink, EyeWideLeft=wide, EyeBlinkRight=0.2))
                out = Mapper().map(f, s, 1)
                levels.append(out["EyeOpenLeft"])
                self.assertEqual(out["EyeOpenRight"], 0.76)
            self.assertTrue(all(a < b for a, b in zip(levels, levels[1:])), levels)
            self.assertEqual((levels[0], levels[4], levels[-1]), (0.0, 0.76, 1.0))

    def test_wide_signal_without_blink_range(self):
        levels = [
            Mapper().map(frame(dict(EyeWideLeft=w)), self.settings, 1)["EyeOpenLeft"]
            for w in (0.0, 0.04, 0.15, 0.25, 0.35, 0.45)
        ]
        self.assertEqual(levels[:2], [0.76, 0.76])
        self.assertEqual(levels[-1], 1.0)
        self.assertTrue(all(a < b for a, b in zip(levels[1:], levels[2:])))

    def test_neutral_calibration_and_swap(self):
        engine = Bridge(self.settings, self.storage)
        v = dict(
            EyeBlinkLeft=0.16,
            EyeBlinkRight=0.03,
            EyeWideLeft=0.12,
            EyeWideRight=0.20,
            EyeSquintLeft=0.18,
            EyeSquintRight=0.09,
        )
        now = time.monotonic()
        samples = [frame(v) for _ in range(11)] + [frame(dict(EyeBlinkLeft=0.94))]
        engine.calibration_frames.extend((now - (11 - i) / 60, f) for i, f in enumerate(samples))
        engine.latest = samples[-1], now
        settings = engine.calibrate()
        guided = summarize(samples, "neutral")
        for key in ("wide_zero", "blink_zero", "squint_zero"):
            self.assertEqual(getattr(settings, key), guided[key])
        self.assertEqual(settings.wide_zero, (0.12, 0.20))
        for swap in (True, False):
            s = replace(settings, swap_eyes=swap)
            rest = Mapper().map(frame(v), s, 1)
            self.assertEqual((rest["EyeOpenLeft"], rest["EyeOpenRight"]), (0.76, 0.76))
            out = Mapper().map(frame(dict(v, EyeWideLeft=0.60, EyeSquintRight=0.6)), s, 1)
            self.assertEqual(out["EyeOpenRight" if swap else "EyeOpenLeft"], 1.0)
            self.assertLess(out["EyeOpenLeft" if swap else "EyeOpenRight"], 0.76)

    def test_bad_calibration_is_rejected(self):
        for key in ("wide_zero", "squint_zero"):
            for bad in ((0.1,), None, (0.0, 1.01), (0.0, float("nan"))):
                with self.assertRaises(ValueError):
                    replace(self.settings, **{key: bad}).validate()

    def test_reopening_halfway_matches_narrowing_to_the_same_pose(self):
        for fast in (False, True):
            for rate in (30, 60, 120):
                s = replace(self.settings, fast_blink=fast, blink_zero=(0.20, 0.15))
                closed = frame(dict(EyeBlinkLeft=1, EyeBlinkRight=0.15))
                partial = frame(dict(EyeBlinkLeft=0.54, EyeBlinkRight=0.15))
                expected = Mapper().map(partial, s, 0)["EyeOpenLeft"]
                m = Mapper()
                self.assertEqual(m.map(closed, s, 0)["EyeOpenLeft"], 0)
                self.assertEqual(m.map(partial, s, 1 / rate)["EyeOpenLeft"], 0)
                self.assertEqual(m.map(closed, s, 2 / rate)["EyeOpenLeft"], 0)
                for i in range(3, rate // 2):
                    result = m.map(partial, s, i / rate)
                self.assertAlmostEqual(result["EyeOpenLeft"], expected, delta=0.005)
                self.assertEqual(result["EyeOpenRight"], 0.76)

    def test_animation_reopens_to_partial_and_then_rest(self):
        m = Mapper()

        def hold(blink):
            f = frame(dict(EyeBlinkLeft=blink))
            for _ in range(30):
                out = m.map(f, self.settings, next(clock) / 60)
                self.assertEqual(out["EyeOpenRight"], 0.76)
            return out["EyeOpenLeft"]

        clock = iter(range(120))
        self.assertEqual(hold(0), 0.76)
        self.assertEqual(hold(1), 0.0)
        self.assertAlmostEqual(hold(0.30), 0.76 * (1 - 0.30 * 1.2), delta=0.005)
        self.assertAlmostEqual(hold(0), 0.76, delta=0.005)
