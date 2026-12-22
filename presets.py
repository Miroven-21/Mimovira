"""Motion-only presets: keep calibration, connection, gains and eye assignment."""

from dataclasses import replace

PRESETS = {
    "Anime": dict(
        animated_blinks=True,
        blink_close_ms=70,
        blink_open_ms=125,
        blink_hold_ms=16,
        blink_smoothing_ms=35,
        studio_motion=True,
        gaze_smoothing_ms=85,
        gaze_stability=0.01,
        preserve_blinks=True,
    ),
    "Natural": dict(
        animated_blinks=True,
        blink_close_ms=50,
        blink_open_ms=80,
        blink_hold_ms=8,
        blink_smoothing_ms=24,
        studio_motion=True,
        gaze_smoothing_ms=55,
        gaze_stability=0.006,
        preserve_blinks=True,
    ),
    "Competitive": dict(
        animated_blinks=True,
        blink_close_ms=35,
        blink_open_ms=55,
        blink_hold_ms=0,
        blink_smoothing_ms=15,
        studio_motion=True,
        gaze_smoothing_ms=30,
        gaze_stability=0.004,
        preserve_blinks=True,
    ),
    "Expressive": dict(
        animated_blinks=True,
        blink_close_ms=85,
        blink_open_ms=150,
        blink_hold_ms=24,
        blink_smoothing_ms=45,
        studio_motion=True,
        gaze_smoothing_ms=95,
        gaze_stability=0.012,
        preserve_blinks=True,
    ),
}


def apply_preset(settings, name):
    result = replace(settings, **PRESETS[name])
    result.validate()
    return result
