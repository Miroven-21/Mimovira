import tempfile
import unittest
from dataclasses import asdict, replace
from pathlib import Path

from bridge import Bridge, FaceFrame, Mapper, Settings, Storage
from diagnostics import pace_frame
from mapping_lab import MappingCapture, evaluate
from motion import MotionFilter
from presets import PRESETS, apply_preset


def frame(blink=0.0, gaze=0.0, number=1):
    return FaceFrame("", "", {"EyeBlinkLeft": blink, "EyeLookOutLeft": gaze}, "test", number)


class StudioMotionTests(unittest.TestCase):
    def test_gaze_noise_is_reduced_without_freezing_intent(self):
        f = MotionFilter()
        v = f.apply_studio("EyeLeftX", 0.0, None, None, 0.085, 0.01)
        samples = []
        for i in range(120):
            v = f.apply_studio("EyeLeftX", 0.004 * (-1) ** i, v, 1 / 60, 0.085, 0.01)
            samples.append(v)
        self.assertLess(max(map(abs, samples)), 0.001)
        for i in range(6):
            v = f.apply_studio("EyeLeftX", 0.7, v, 1 / 60, 0.085, 0.01)
        self.assertGreater(v, 0.65)
        self.assertLessEqual(v, 0.7)

    def test_gaze_controls_independent_of_head_and_lids(self):
        a, b = Mapper(), Mapper()
        s = Settings(studio_motion=True, animated_blinks=True)
        slow = replace(s, gaze_smoothing_ms=250, gaze_stability=0.02)
        for m, settings in ((a, s), (b, slow)):
            m.map(frame(), settings, 0.0)
        x = a.map(frame(1, 0.7), s, 0.016)
        y = b.map(frame(1, 0.7), slow, 0.016)
        self.assertNotEqual(x["EyeLeftX"], y["EyeLeftX"])
        self.assertEqual(
            {k: v for k, v in x.items() if k not in ("EyeLeftX", "EyeLeftY", "EyeRightX", "EyeRightY")},
            {k: v for k, v in y.items() if k not in ("EyeLeftX", "EyeLeftY", "EyeRightX", "EyeRightY")},
        )

    def test_preset_preserves_calibration_and_connection(self):
        s = Settings(
            head_zero=(0.1, 0.2, 0.3),
            gaze_zero=(0.1, 0.2, 0.3, 0.4),
            blink_sync="always",
            swap_eyes=True,
            fps=90,
            udp_port=1234,
            head_gain=1.8,
            eye_occlusion_hold=False,
        )
        for name, changes in PRESETS.items():
            result = apply_preset(s, name)
            self.assertEqual(
                {k: v for k, v in asdict(s).items() if k not in changes},
                {k: v for k, v in asdict(result).items() if k not in changes},
            )

    def test_intermediate_sample_is_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            for enabled in (False, True):
                s = Settings(animated_blinks=True, preserve_blinks=enabled, fast_blink=True)
                b = Bridge(s, Storage(Path(tmp)))
                b.latest = (frame(), 1.0)
                b._mapped(1.0)
                blink = (frame(1.0, number=2), 1.005)
                opened = (frame(number=3), 1.01)
                b.pending_samples.extend((blink, opened))
                b.latest = opened
                b._mapped(1.016)
                outputs = [b._mapped(1 + i / 60)[0]["EyeOpenLeft"] for i in range(2, 25)]
                self.assertEqual(min(outputs), 0.0 if enabled else 1.0)
                self.assertEqual(outputs[-1], 1.0)
                self.assertFalse(b.pending_samples)

    def test_discard_old_intermediate_samples_and_bound_queue(self):
        with tempfile.TemporaryDirectory() as tmp:
            b = Bridge(Settings(animated_blinks=True, preserve_blinks=True), Storage(Path(tmp)))
            b.latest = (frame(), 1.0)
            b._mapped(1.0)
            for i in range(20):
                b.pending_samples.append((frame(1), 1.001 + i * 0.001))
            self.assertEqual(len(b.pending_samples), 8)
            b.latest = (frame(), 1.19)
            b.pending_samples.append(b.latest)
            for i in range(10):
                self.assertEqual(b._mapped(1.2 + i / 60)[0]["EyeOpenLeft"], 1.0)

    def test_mid_wink_sync_rejoins_both_lids(self):
        m = Mapper()
        s = Settings(animated_blinks=True, fast_blink=True)
        m.map(frame(), s, 0)
        m.map(frame(1), s, 0.016)
        m.map(frame(), s, 0.032)
        for i in range(3, 25):
            v = m.map(frame(), replace(s, blink_sync="always"), i / 60)
            self.assertEqual(v["EyeOpenLeft"], v["EyeOpenRight"])
        self.assertEqual(v["EyeOpenLeft"], 1.0)

    def test_frame_pacing_avoids_short_catchup_interval(self):
        target, missed = pace_frame(1, 1.011, 60, started=1.01)
        self.assertAlmostEqual(target, 1.025)
        self.assertEqual(missed, 0)

    def test_new_settings_migrate_and_validate(self):
        with tempfile.TemporaryDirectory() as tmp:
            storage = Storage(Path(tmp))
            (storage.directory / "settings.json").write_text('{"blink_gain":1.4}')
            s = storage.load_settings()
            self.assertTrue(s.studio_motion and s.preserve_blinks)
            storage.save_settings(
                replace(s, studio_motion=False, preserve_blinks=False, gaze_smoothing_ms=80)
            )
            s = storage.load_settings()
            self.assertFalse(s.studio_motion or s.preserve_blinks)
            self.assertEqual(s.gaze_smoothing_ms, 80)
            for change in (
                {"studio_motion": "yes"},
                {"preserve_blinks": 1},
                {"gaze_stability": 0.1},
                {"gaze_smoothing_ms": -1},
            ):
                with self.assertRaises(ValueError):
                    replace(s, **change).validate()

    def test_capture_replays_studio_filter_and_intermediate_blinks(self):
        import time

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            s = Settings(studio_motion=True, preserve_blinks=True, animated_blinks=True)
            b = Bridge(s, Storage(root))
            now = time.monotonic()
            b.capture = MappingCapture(root / "trace.jsonl")
            b.latest = (frame(), now)
            b._mapped(now)
            b.pending_samples.append((frame(1, 0.3), now + 0.005))
            b.latest = (frame(0, 0.2), now + 0.012)
            b.pending_samples.append(b.latest)
            b._mapped(now + 0.016)
            b._mapped(now + 0.032)
            b.stop_capture()
            result = evaluate(root / "trace.jsonl", s)
            self.assertEqual(result["mapping_ticks"], 4)
            self.assertEqual(result["baseline_max_error"], 0)

    def test_headless_stops_and_releases_threads(self):
        import threading

        from headless import run
        from tests.test_bridge import MockVTS, until

        with tempfile.TemporaryDirectory() as tmp, MockVTS() as mock:
            b = Bridge(Settings(demo=True, vts_port=mock.port), Storage(Path(tmp)))
            worker = threading.Thread(target=run, args=(b, lambda *a, **kw: None))
            worker.start()
            try:
                until(lambda: b.snapshot().sent >= 5)
            finally:
                b.stop_event.set()
                worker.join(5)
            self.assertFalse(worker.is_alive())
            self.assertFalse(b.running)
