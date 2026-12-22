import unittest
from dataclasses import replace

from bridge import FaceFrame, Mapper, Settings


def frame(**values):
    return FaceFrame("test", "test", values, "test", 1)


class UpgradeTests(unittest.TestCase):
    def test_fast_blink_closes_and_reopens_without_smoothing(self):
        m = Mapper()
        s = Settings(
            fast_blink=True,
            blink_zero=(0.2, 0.3),
            blink_closed=(0.6, 0.7),
            blink_smoothing_ms=120,
            eye_open_gain=1,
            blink_gain=1,
        )
        m.map(frame(EyeBlinkLeft=0.2, EyeBlinkRight=0.3), s, 0)
        self.assertEqual(m.map(frame(EyeBlinkLeft=0.5, EyeBlinkRight=0.3), s, 0.016)["EyeOpenLeft"], 0)
        self.assertEqual(m.map(frame(EyeBlinkLeft=0.2, EyeBlinkRight=0.3), s, 0.032)["EyeOpenLeft"], 1)

    def test_sync_closes_both(self):
        s = Settings(fast_blink=True, blink_sync="always")
        v = Mapper().map(frame(EyeBlinkLeft=0.8), s, 0)
        self.assertEqual((v["EyeOpenLeft"], v["EyeOpenRight"]), (0, 0))

    def test_jaw_range(self):
        s = Settings(jaw_range=(0.1, 0.5), mouth_gain=1)
        self.assertEqual(Mapper().map(frame(JawOpen=0.5), s, 0)["MouthOpen"], 1)
        self.assertEqual(Mapper().map(frame(JawOpen=0.1), s, 0)["MouthOpen"], 0)

    def test_offsets_after_inversion(self):
        s = Settings(invert_y=True, pitch_offset=-10, yaw_offset=5)
        v = Mapper().map(frame(), s, 0)
        self.assertEqual((v["FaceAngleX"], v["FaceAngleY"]), (5, -10))

    def test_invalid_range(self):
        for s in (
            Settings(blink_closed=(0, 1)),
            Settings(jaw_range=(0.5, 0.51)),
            Settings(pitch_offset=31),
        ):
            with self.assertRaises(ValueError):
                s.validate()

    def test_adaptive_moves_faster(self):
        outputs = []
        for adaptive in (False, True):
            m = Mapper()
            s = Settings(adaptive_smoothing=adaptive, smoothing_ms=150)
            m.map(frame(), s, 0)
            outputs.append(m.map(frame(HeadYaw=0.5), s, 0.016)["FaceAngleX"])
        self.assertGreater(outputs[1], outputs[0])

    def test_smile_squint_guard_prevents_false_blink_but_allows_full_laugh_close(self):
        m = Mapper()
        guarded = Settings(
            smoothing_ms=0,
            blink_smoothing_ms=0,
            blink_gain=1,
            eye_open_gain=1,
            smile_squint_compensation=0.6,
        )
        smile_squint = frame(
            EyeBlinkLeft=0.45, EyeSquintLeft=0.8, CheekSquintLeft=0.8, MouthSmileLeft=0.9
        )
        guarded_result = m.map(smile_squint, guarded, 0)
        plain_result = Mapper().map(smile_squint, replace(guarded, smile_squint_compensation=0), 0)
        self.assertGreater(guarded_result["EyeOpenLeft"], plain_result["EyeOpenLeft"])
        laugh_closed = frame(
            EyeBlinkLeft=0.9, EyeSquintLeft=0.8, CheekSquintLeft=0.8, MouthSmileLeft=0.9
        )
        self.assertEqual(Mapper().map(laugh_closed, guarded, 0.016)["EyeOpenLeft"], 0)

    def test_eye_hysteresis_holds_closed_until_clearly_reopened(self):
        m = Mapper()
        s = Settings(
            smoothing_ms=0,
            blink_smoothing_ms=0,
            blink_gain=1,
            eye_open_gain=1,
            smile_squint_compensation=0.6,
        )
        m.map(frame(), s, 0)
        self.assertEqual(
            m.map(
                frame(EyeBlinkLeft=0.9, EyeSquintLeft=0.7, CheekSquintLeft=0.7, MouthSmileLeft=0.9),
                s,
                0.016,
            )["EyeOpenLeft"],
            0,
        )
        # Borderline smiling squint should remain closed on the very next frame instead of flickering half-open.
        self.assertEqual(
            m.map(
                frame(EyeBlinkLeft=0.52, EyeSquintLeft=0.9, CheekSquintLeft=0.9, MouthSmileLeft=0.9),
                s,
                0.032,
            )["EyeOpenLeft"],
            0,
        )
        # A clearly reopened eye must still release correctly.
        reopened = m.map(frame(EyeBlinkLeft=0.1, EyeWideLeft=0.4), s, 0.048)["EyeOpenLeft"]
        self.assertGreater(reopened, 0.8)
