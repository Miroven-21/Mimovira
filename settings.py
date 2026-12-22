"""Tracking defaults, saved configuration migration and validation."""

from __future__ import annotations

import math
from dataclasses import dataclass, replace

import model_support

DEFAULT_RESTING_OPEN = 0.76


def upgrade_eye_settings(data):
    """Migrate legacy settings and profile dictionaries in one place."""
    if "lizmeta" in data and "independent_inputs" not in data:
        data = dict(data, independent_inputs=data["lizmeta"])
    if "wide_zero" not in data and data.get("resting_open") == 1.0:
        return dict(data, resting_open=DEFAULT_RESTING_OPEN)
    return data


@dataclass(frozen=True)
class Settings:
    udp_port: int = 11111
    vts_port: int = 8001
    fps: int = 60
    smoothing_ms: float = 100.0
    blink_smoothing_ms: float = 8.0
    animated_blinks: bool = False  # legacy programmatic callers; desktop defaults enable it
    blink_close_ms: float = 65.0
    blink_open_ms: float = 115.0
    blink_hold_ms: float = 16.0
    head_gain: float = 1.0
    mouth_gain: float = 1.5
    cheek_puff_gain: float = 2.0
    cheek_puff_deadzone: float = 0.03
    pout_assist: float = 0.65
    mouth_engine: bool = False
    lip_seal_assist: float = 1.0
    vowel_shape_assist: float = 0.65
    mouth_smoothing_ms: float = 25.0
    tongue_gain: float = 1.0
    blink_gain: float = 1.2
    eye_open_gain: float = 1.0
    resting_open: float = 1.0
    eye_gain: float = 1.0
    smile_gain: float = 1.0
    brow_gain: float = 1.0
    blink_sync: str = "never"
    tracking_lost: str = "idle"
    phone_orientation: str = "portrait"
    invert_x: bool = False
    invert_y: bool = False
    invert_z: bool = False
    swap_eyes: bool = False
    invert_gaze: bool = False
    advanced_mode: bool = False
    demo: bool = False
    head_zero: tuple[float, float, float] = (0.0, 0.0, 0.0)
    gaze_zero: tuple[float, float, float, float] = (0.0, 0.0, 0.0, 0.0)
    blink_zero: tuple[float, float] = (0.0, 0.0)

    blink_closed: tuple[float, float] = (1.0, 1.0)
    jaw_range: tuple[float, float] = (0.0, 1.0)
    yaw_offset: float = 0.0
    pitch_offset: float = 0.0
    roll_offset: float = 0.0
    fast_blink: bool = False
    stable_eyelids: bool = True
    blink_threshold: float = 0.65
    smile_squint_compensation: float = 0.60
    down_blink_assist: float = 0.65
    eye_occlusion_hold: bool = True
    eye_hold_angle: float = 25.0
    reverse_occlusion_side: bool = False
    adaptive_smoothing: bool = False
    advanced_filter: bool = False
    gaze_deadzone: float = 0.0
    recovery_ms: float = 0.0
    body_follow: float = 0.0
    studio_motion: bool = False
    gaze_smoothing_ms: float = 75.0
    gaze_stability: float = 0.008
    preserve_blinks: bool = False
    face_motion_v2: bool = False
    articulation_v2: bool = False
    motion_adaptation: float = 0.85
    brow_smoothing_ms: float = 65.0
    vowel_a_gain: float = 1.0
    vowel_i_gain: float = 1.0
    vowel_u_gain: float = 1.0
    vowel_e_gain: float = 1.0
    vowel_o_gain: float = 1.0

    raise_action: str = "Off"
    tilt_action: str = "Off"
    gesture_model: str = ""
    independent_inputs: bool = False
    swap_brows: bool = False

    wide_zero: tuple[float, float] = (0.0, 0.0)
    squint_zero: tuple[float, float] = (0.0, 0.0)

    @classmethod
    def desktop(cls):
        return cls(
            animated_blinks=True,
            blink_smoothing_ms=30,
            studio_motion=True,
            preserve_blinks=True,
            resting_open=DEFAULT_RESTING_OPEN,
        )

    @classmethod
    def from_saved(cls, data):
        if not isinstance(data, dict):
            raise ValueError("Settings must be a JSON object.")
        # Pre-slider configs have their own legacy blink timing and range.
        defaults = cls(animated_blinks=True, studio_motion=True, preserve_blinks=True)
        data = upgrade_eye_settings(data)
        return replace(
            defaults,
            **{k: v for k, v in data.items() if k in cls.__dataclass_fields__ and k != "demo"},
        )

    def validate(self) -> None:
        if not isinstance(self.gesture_model, str) or len(self.gesture_model) > 256:
            raise ValueError("Invalid gesture model")
        if not all(model_support.valid_action(a) for a in (self.raise_action, self.tilt_action)):
            raise ValueError("Unknown expression")
        for key, field in self.__dataclass_fields__.items():
            if type(field.default) is bool and type(getattr(self, key)) is not bool:
                raise ValueError(f"{key} must be a boolean")
        if self.blink_sync not in ("never", "always", "when_turning"):
            raise ValueError("Invalid blink sync mode")
        if self.tracking_lost not in ("hold", "idle", "sleep"):
            raise ValueError("Invalid tracking loss mode")
        if self.phone_orientation not in (
            "portrait",
            "landscape_left",
            "landscape_right",
            "upside_down",
        ):
            raise ValueError(
                "Phone orientation must be portrait, camera left, camera right or upside down"
            )
        for port in (self.udp_port, self.vts_port):
            if type(port) is not int or not 1 <= port <= 65535:
                raise ValueError("Port must be an integer from 1 to 65535")
        if type(self.fps) is not int or not 15 <= self.fps <= 120:
            raise ValueError("Send FPS must be an integer from 15 to 120")
        limits = {
            "motion_adaptation": (0, 1),
            "brow_smoothing_ms": (0, 250),
            **{f"vowel_{k}_gain": (0.25, 2.5) for k in "aiueo"},
            "gaze_smoothing_ms": (0, 250),
            "gaze_stability": (0, 0.05),
            "gaze_deadzone": (0, 0.25),
            "recovery_ms": (0, 500),
            "body_follow": (0, 1),
            "smoothing_ms": (0, 250),
            "blink_smoothing_ms": (0, 120),
            "blink_close_ms": (25, 180),
            "blink_open_ms": (30, 250),
            "blink_hold_ms": (0, 100),
            "head_gain": (0.1, 3),
            "mouth_gain": (0.1, 4),
            "cheek_puff_gain": (0.1, 5),
            "cheek_puff_deadzone": (0, 0.5),
            "pout_assist": (0, 1),
            "lip_seal_assist": (0, 1),
            "vowel_shape_assist": (0, 1),
            "mouth_smoothing_ms": (0, 120),
            "tongue_gain": (0.1, 3),
            "blink_gain": (0.1, 3),
            "eye_open_gain": (0.1, 3),
            "resting_open": (0.2, 1),
            "eye_gain": (0.1, 3),
            "smile_gain": (0.1, 3),
            "brow_gain": (0.1, 3),
            "yaw_offset": (-30, 30),
            "pitch_offset": (-30, 30),
            "roll_offset": (-30, 30),
            "blink_threshold": (0.15, 1),
            "smile_squint_compensation": (0, 1),
            "down_blink_assist": (0, 1),
            "eye_hold_angle": (15, 60),
        }
        for name, (low, high) in limits.items():
            value = getattr(self, name)
            if (
                type(value) not in (float, int)
                or not low <= value <= high
                or not math.isfinite(value)
            ):
                raise ValueError(f"{name} is out of range")
        for name, size in (
            ("head_zero", 3),
            ("gaze_zero", 4),
            ("blink_zero", 2),
            ("blink_closed", 2),
            ("jaw_range", 2),
            ("wide_zero", 2),
            ("squint_zero", 2),
        ):
            values = getattr(self, name)
            if (
                not isinstance(values, (tuple, list))
                or len(values) != size
                or any(type(v) not in (int, float) or not -10 <= v <= 10 for v in values)
            ):
                raise ValueError(f"Invalid {name} calibration")
        if len(self.blink_zero) != 2 or not all(
            isinstance(v, (float, int)) and math.isfinite(v) and 0 <= v < 0.9
            for v in self.blink_zero
        ):
            raise ValueError("Invalid eye openness calibration")

        for pair in (self.wide_zero, self.squint_zero):
            if (
                not isinstance(pair, (list, tuple))
                or len(pair) != 2
                or not all(type(v) in (int, float) and 0 <= v <= 1 for v in pair)
            ):
                raise ValueError("Invalid neutral eyelid calibration")
        if len(self.blink_closed) != 2 or any(
            not math.isfinite(c) or c > 1 or c - z < 0.05
            for c, z in zip(self.blink_closed, self.blink_zero)
        ):
            raise ValueError(
                "Closed-eye calibration must exceed open-eye baseline by at least 0.05"
            )
        if (
            len(self.jaw_range) != 2
            or not all(math.isfinite(x) for x in self.jaw_range)
            or not 0 <= self.jaw_range[0] < self.jaw_range[1] <= 1
            or self.jaw_range[1] - self.jaw_range[0] < 0.05
        ):
            raise ValueError("Invalid jaw calibration range")
