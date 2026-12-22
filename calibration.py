"""Robust, local-only calibration from distinct ARKit frames."""

from dataclasses import replace
from statistics import median

from mapper import clamp, eye_direction, neutral_eyes

STEPS = (
    ("neutral", "Look straight ahead with naturally open eyes and relaxed face."),
    ("eyes_closed", "Close both eyes gently and hold them closed."),
    ("mouth_open", "Open your mouth comfortably wide and hold."),
    ("smile", "Smile naturally and hold the expression."),
    ("brows", "Raise both eyebrows and hold."),
)


def summarize(frames, kind):
    if len(frames) < 12:
        raise ValueError("Not enough live frames. Check the phone connection and retry.")
    vals = [f.values for f in frames]

    def med(key):
        if any(key not in v for v in vals):
            raise ValueError("Required tracking data missing; retry in ARKit mode.")
        return median(v[key] for v in vals)

    def shape(key):
        return clamp(med(key))

    def jaw():
        return median(clamp(clamp(v["JawOpen"]) - 0.3 * clamp(v["MouthClose"])) for v in vals)

    if kind == "neutral":
        if any("EyeBlinkLeft" not in v or "EyeBlinkRight" not in v for v in vals):
            raise ValueError("Required tracking data missing. Retry in ARKit mode.")
        return {
            "head_zero": tuple(med(k) for k in ("HeadYaw", "HeadPitch", "HeadRoll")),
            "gaze_zero": tuple(
                median(eye_direction(v, s)[i] for v in vals) for s in ("Left", "Right") for i in (0, 1)
            ),
            **neutral_eyes(vals),
            "jaw_low": jaw(),
        }
    if kind == "eyes_closed":
        return {"blink_closed": tuple(shape("EyeBlink" + s) for s in ("Left", "Right"))}
    if kind == "mouth_open":
        return {"jaw_high": jaw()}
    if kind == "smile":
        strength = (
            shape("MouthSmileLeft")
            + shape("MouthSmileRight")
            - shape("MouthFrownLeft")
            - shape("MouthFrownRight")
        ) / 2
        if strength < 0.08:
            raise ValueError("Smile not detected clearly; retry.")
        return {"smile_gain": min(3, max(0.1, 1 / strength))}
    if kind == "brows":
        strength = (
            sum(
                shape("BrowInnerUp") + shape("BrowOuterUp" + s) - shape("BrowDown" + s)
                for s in ("Left", "Right")
            )
            / 2
        )
        if strength < 0.08:
            raise ValueError("Brow raise not detected clearly; retry.")
        return {"brow_gain": min(3, max(0.1, 1 / strength))}
    raise ValueError("Unknown step")


def apply_calibration(settings, data):
    candidate = replace(
        settings,
        **{k: v for k, v in data.items() if k not in ("jaw_low", "jaw_high")},
        jaw_range=(data["jaw_low"], data["jaw_high"]),
        mouth_gain=1,
        eye_open_gain=1,
        blink_gain=1,
        fast_blink=(settings.fast_blink or settings.stable_eyelids or settings.resting_open >= 1.0),
    )
    candidate.validate()
    return candidate
