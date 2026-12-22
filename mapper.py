"""Convert calibrated facial coefficients to model inputs, one frame at a time."""

from __future__ import annotations

import math
from statistics import median

from advanced import derive
from eyelids import Eyelids
from livelink import FaceFrame
from motion import MotionFilter, apply_face, deadzone
from mouth_engine import derive_articulation, derive_mouth
from settings import Settings


def clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def eye_direction(values: dict[str, float], side: str) -> tuple[float, float]:
    """Physical eye direction before calibration, gain, inversion, or eye swap."""

    def shape(key):
        return clamp(values.get(key, 0.0))

    x = shape(f"EyeLookOut{side}") - shape(f"EyeLookIn{side}")
    if side == "Right":
        x = -x
    y = shape(f"EyeLookUp{side}") - shape(f"EyeLookDown{side}")
    return x, y


def neutral_eyes(samples):
    """Use physical sides, before swap. Ignore isolated spikes at calibration."""

    def pair(key):
        return tuple(
            clamp(median(v.get(key + side, 0.0) for v in samples)) for side in ("Left", "Right")
        )

    return dict(
        blink_zero=pair("EyeBlink"),
        wide_zero=pair("EyeWide"),
        squint_zero=pair("EyeSquint"),
    )


def eye_aperture(settings, index, blink_sample, blink, wide, squint):
    """Map closure, neutral and deliberate widening to distinct lid heights."""
    rest = settings.resting_open
    direct = not (settings.fast_blink or settings.stable_eyelids)
    # Below neutral, a reduction in the blink coefficient is also useful
    # when the phone reports little EyeWide. Reject tiny baseline jitter.
    baseline = settings.blink_zero[index]
    release = clamp((baseline - blink_sample - 0.012) / max(0.14, baseline - 0.012))
    if direct:
        # A weak resting blink can drop to zero during ordinary gaze changes.
        # Leave full extension to a clear widening signal.
        release = min(0.48, release * 0.6)
    wide_span = max(0.05, min(0.40, 0.95 - settings.wide_zero[index]))
    widening = max(release, clamp((wide - 0.05) / wide_span))
    widening = widening * widening * (3.0 - 2.0 * widening)
    # A squint can narrow the lids even when EyeBlink barely moves.
    narrow = max(0.0, squint - settings.squint_zero[index])
    if direct:
        # Keep a continuous response through the former blink threshold.
        # Squint also works on phones where narrowing barely changes EyeBlink.
        # Taper the last part of the curve into a complete animated closure.
        closure = clamp(blink * settings.blink_gain)
        if closure > 0.70:
            closure = min(1.0, 0.70 + (closure - 0.70) * 1.5)
        open_fraction = (1.0 - closure) * (1.0 - 0.62 * narrow)
    else:
        open_fraction = clamp(1.0 - blink * settings.blink_gain) * (1.0 - 0.25 * narrow)

    # Gain bends the curve while retaining all three anchors. Multiplication
    # followed by clipping used to erase partial openings at high gain.
    def curve(x):
        return x / (x + (1.0 - x) / settings.eye_open_gain)

    return curve(open_fraction) * (rest + (1.0 - rest) * curve(widening))


class Mapper:
    def __init__(self):
        self.previous: dict[str, float] = {}
        self.last_time: float | None = None
        self.blink_latched = {}
        self.partial_reopen_since = {}
        self.stable_eye_latched = {}
        self.stable_eye_config = None
        self.eye_closed_state = {}
        self.instant_eye_close = {}
        self.eye_memory = {}
        self.eye_turn_closed = {}
        self.eye_down_context = {}
        self.eye_down_latched = {}
        self.hidden_eye = None
        self.turn_closed_side = None
        self.eye_hold_config = None
        self.motion_filter = MotionFilter()
        self.eyelids = Eyelids()

    def reset(self) -> None:
        self.previous.clear()
        self.blink_latched.clear()
        self.partial_reopen_since.clear()
        self.stable_eye_latched.clear()
        self.stable_eye_config = None
        self.eye_closed_state.clear()
        self.instant_eye_close.clear()
        self.eye_memory.clear()
        self.eye_turn_closed.clear()
        self.eye_down_context.clear()
        self.eye_down_latched.clear()
        self.hidden_eye = None
        self.turn_closed_side = None
        self.eye_hold_config = None
        self.motion_filter.reset()
        self.eyelids.reset()
        self.last_time = None

    def _turned_lids(self, settings, yaw, calibrated, values, normal):
        """Blend to the near eye as the other one leaves the camera view."""
        angle = abs(yaw)
        start = settings.eye_hold_angle - 7.0
        if angle <= start:
            self.turn_closed_side = None
            return normal

        # The tracker reports physical sides. Only the mapped output is swapped.
        signed = -yaw if settings.reverse_occlusion_side else yaw
        near = "Right" if signed >= 0 else "Left"
        target = ("Left" if near == "Right" else "Right") if settings.swap_eyes else near
        opening = values["EyeOpen" + target]
        blink = calibrated[near]
        # Live Link may under-report a closed lid in profile. Taper the
        # remaining gap, and use a separate release point to reject noise.
        depth = clamp((angle - settings.eye_hold_angle) / 10.0)
        close_at = clamp(settings.blink_threshold, 0.48, 0.72) + 0.09 * (1.0 - depth)
        was_shut = self.turn_closed_side == near
        threshold = close_at - 0.16 if was_shut else close_at
        if blink >= threshold:
            self.turn_closed_side = near
            opening = 0.0
        else:
            self.turn_closed_side = None
            taper = clamp((close_at - blink) / 0.16)
            opening *= taper * taper * (3.0 - 2.0 * taper)

        weight = clamp((angle - start) / 7.0)
        weight = weight * weight * (3.0 - 2.0 * weight)
        return (1.0 - weight) * normal + weight * opening

    def map(self, frame: FaceFrame, settings: Settings, now: float) -> dict[str, float]:
        v = frame.values

        def shape(key):
            return clamp(v.get(key, 0.0))

        yaw, pitch, roll, camera_yaw = self._pose(v, settings)
        held, direct, calibrated_blink = self._eye_context(settings, shape, camera_yaw)
        result = {}
        for axis, value, inverse, offset in zip(
            "XYZ",
            (yaw, pitch, roll),
            (settings.invert_x, settings.invert_y, settings.invert_z),
            (settings.yaw_offset, settings.pitch_offset, settings.roll_offset),
        ):
            angle = math.degrees(value) * settings.head_gain
            result[f"FaceAngle{axis}"] = clamp((-angle if inverse else angle) + offset, -30.0, 30.0)
        self._expressions(v, settings, shape, result)
        self._map_eyes(v, settings, shape, result, held, direct, calibrated_blink, camera_yaw, now)
        if settings.body_follow > 0:
            for axis in "XYZ":
                result[f"BodyAngle{axis}"] = result[f"FaceAngle{axis}"] * settings.body_follow
        if settings.advanced_mode:
            extra = derive(v, settings.swap_eyes, settings.jaw_range)
            result.update({k: val for k, val in extra.items() if k not in result})
        if held is not None:
            # Also hold gaze and advanced squint inputs, not just the eyelid.
            result.update(self.eye_memory[held])
        dt = max(0.0, now - self.last_time) if self.last_time is not None else None
        self.last_time = now
        self._smooth(result, settings, held, shape, dt)
        return self._finish_eyes(
            result, settings, held, direct, dt, now, yaw, camera_yaw, calibrated_blink
        )

    @staticmethod
    def _pose(v, settings):
        yaw, pitch, roll = (
            v.get(key, 0.0) - settings.head_zero[i]
            for i, key in enumerate(("HeadYaw", "HeadPitch", "HeadRoll"))
        )
        if settings.phone_orientation == "landscape_left":
            yaw, pitch = pitch, -yaw
        elif settings.phone_orientation == "landscape_right":
            yaw, pitch = -pitch, yaw
        elif settings.phone_orientation == "upside_down":
            yaw, pitch = -yaw, -pitch
        if settings.phone_orientation != "portrait":
            # Sideways/upside-down poses can cross the -pi/pi roll boundary.
            roll = math.remainder(roll, 2 * math.pi)
        # Occlusion is relative to the camera, not model offsets, gain or inverted yaw.
        camera_yaw = v.get("HeadYaw", 0.0)
        if settings.phone_orientation == "landscape_left":
            camera_yaw = v.get("HeadPitch", 0.0)
        elif settings.phone_orientation == "landscape_right":
            camera_yaw = -v.get("HeadPitch", 0.0)
        elif settings.phone_orientation == "upside_down":
            camera_yaw = -camera_yaw
        camera_yaw = math.degrees(math.remainder(camera_yaw, 2 * math.pi))
        return yaw, pitch, roll, camera_yaw

    def _eye_context(self, settings, shape, camera_yaw):
        hold_config = (
            settings.eye_occlusion_hold,
            settings.eye_hold_angle,
            settings.reverse_occlusion_side,
            settings.swap_eyes,
            settings.phone_orientation,
            settings.advanced_mode,
            tuple(settings.blink_zero),
            tuple(settings.blink_closed),
            tuple(settings.wide_zero),
            tuple(settings.squint_zero),
        )
        if hold_config != self.eye_hold_config:
            self.eye_memory.clear()
            self.eye_turn_closed.clear()
            self.eye_down_context.clear()
            self.eye_down_latched.clear()
            self.turn_closed_side = None
            self.hidden_eye = None
            self.eye_hold_config = hold_config
        if settings.eye_occlusion_hold:
            # Positive camera yaw is assumed to hide the physical left eye.
            # The reverse option accommodates alternate source conventions.
            signed = -camera_yaw if settings.reverse_occlusion_side else camera_yaw
            physical = "Left" if signed >= 0 else "Right"
            target = ("Right" if physical == "Left" else "Left") if settings.swap_eyes else physical
            enter = settings.eye_hold_angle
            exit_angle = enter - 7.0
            if abs(signed) >= enter:
                self.hidden_eye = target
            elif self.hidden_eye != target or abs(signed) <= exit_angle:
                self.hidden_eye = None
        else:
            self.hidden_eye = None
        held = self.hidden_eye if self.hidden_eye in self.eye_memory else None
        direct = settings.resting_open < 1.0 and not (
            settings.fast_blink or settings.stable_eyelids
        )
        stable_config = (
            settings.stable_eyelids,
            settings.fast_blink,
            settings.blink_sync,
            settings.blink_threshold,
            *hold_config,
        )
        if stable_config != self.stable_eye_config:
            self.blink_latched.clear()
            self.eye_closed_state.clear()
            self.partial_reopen_since.clear()
            self.stable_eye_latched.clear()
            self.stable_eye_config = stable_config
        # Both coefficients are calibrated independently; never compare raw phone
        # values directly when one eye has a different resting/closed range.
        calibrated_blink = {
            side: clamp((shape(f"EyeBlink{side}") - z) / (c - z))
            for side, z, c in zip(("Left", "Right"), settings.blink_zero, settings.blink_closed)
        }
        if not settings.down_blink_assist:
            self.eye_down_context.clear()
            self.eye_down_latched.clear()
        return held, direct, calibrated_blink

    @staticmethod
    def _expressions(v, settings, shape, result):
        left_smile, right_smile = shape("MouthSmileLeft"), shape("MouthSmileRight")
        left_brow = clamp(
            0.5
            + 0.5
            * settings.brow_gain
            * (shape("BrowInnerUp") + shape("BrowOuterUpLeft") - shape("BrowDownLeft"))
        )
        right_brow = clamp(
            0.5
            + 0.5
            * settings.brow_gain
            * (shape("BrowInnerUp") + shape("BrowOuterUpRight") - shape("BrowDownRight"))
        )
        jaw_min, jaw_max = settings.jaw_range
        jaw = clamp((shape("JawOpen") - 0.3 * shape("MouthClose") - jaw_min) / (jaw_max - jaw_min))
        puff = clamp(
            deadzone(shape("CheekPuff"), settings.cheek_puff_deadzone) * settings.cheek_puff_gain
        )
        mouth_form = clamp(
            settings.smile_gain
            * (left_smile + right_smile - shape("MouthFrownLeft") - shape("MouthFrownRight"))
            / 2,
            -1,
            1,
        )
        # Optional approximation for ordinary MouthSmile -> MouthForm rigs.
        # True cheek inflation remains a separate input; lip pucker alone must
        # not falsely inflate the cheeks. Suppress the approximation during
        # open-mouth speech, rounded vowels, strong smiles and tongue gestures.
        pucker = shape("MouthPucker") * (1 - shape("MouthFunnel"))
        closed_gate = clamp((0.32 - jaw) / 0.22)
        smile_gate = clamp((0.5 - max(left_smile, right_smile)) / 0.3)
        intent = max(puff, deadzone(pucker, 0.15))
        weight = settings.pout_assist * intent * closed_gate * smile_gate * (1 - shape("TongueOut"))
        mouth_form = mouth_form + weight * (-1 - mouth_form)
        result.update(
            {
                "MouthOpen": clamp(jaw * settings.mouth_gain),
                "MouthSmile": clamp(mouth_form, -1, 1),
                "MouthX": clamp(shape("MouthRight") - shape("MouthLeft"), -1, 1),
                "Brows": (left_brow + right_brow) / 2,
                "BrowLeftY": left_brow,
                "BrowRightY": right_brow,
                "CheekPuff": puff,
                "TongueOut": shape("TongueOut"),
                "EyeSmileLeft": clamp(settings.smile_gain * shape("CheekSquintLeft")),
                "EyeSmileRight": clamp(settings.smile_gain * shape("CheekSquintRight")),
            }
        )
        if settings.mouth_engine:
            if settings.articulation_v2:
                raw_jaw = clamp((shape("JawOpen") - jaw_min) / (jaw_max - jaw_min))
                mouth_values, mouth_extras, advanced_mouth = derive_articulation(
                    v, raw_jaw, mouth_form, puff, settings
                )
            else:
                mouth_values, mouth_extras = derive_mouth(v, jaw, mouth_form, puff, settings)
                advanced_mouth = {}
            result.update(mouth_values)
            if settings.advanced_mode:
                result.update(mouth_extras)
                result.update(advanced_mouth)

    def _map_eyes(
        self, v, settings, shape, result, held, direct, calibrated_blink, camera_yaw, now
    ):
        for target_side in ("Left", "Right"):
            if target_side == held:
                # Do not update blink latches from unreliable hidden-eye samples.
                self.partial_reopen_since.pop(target_side, None)
                result.update(self.eye_memory[target_side])
                continue
            side = (
                ("Right" if target_side == "Left" else "Left")
                if settings.swap_eyes
                else target_side
            )
            raw_blink = calibrated_blink[side]
            index = 0 if side == "Left" else 1
            eye_wide = shape(f"EyeWide{side}")
            if settings.resting_open < 1.0:
                eye_wide = max(0.0, eye_wide - settings.wide_zero[index])
            eye_squint = shape(f"EyeSquint{side}")
            cheek_squint = shape(f"CheekSquint{side}")
            mouth_smile = shape(f"MouthSmile{side}")
            smile_squint = clamp(0.4 * mouth_smile + 0.3 * cheek_squint + 0.3 * eye_squint)
            # Smile/squint compensation is strongest in the middle of the blink range,
            # where ARKit often confuses smiling eyes for partial closure. It fades out
            # again near full closure so fully closed laughing eyes still register closed.
            midrange_weight = 4 * raw_blink * (1 - raw_blink)
            compensated = settings.smile_squint_compensation * smile_squint * midrange_weight
            if direct:
                # Narrowing alone is not evidence of smiling. Keep the response
                # monotonic even during a broad smile.
                compensated = (
                    0.18
                    * settings.smile_squint_compensation
                    * min(mouth_smile, cheek_squint)
                    * midrange_weight
                )
            blink = clamp(raw_blink - compensated)
            if settings.resting_open < 1.0:
                eye_open = eye_aperture(
                    settings,
                    index,
                    shape(f"EyeBlink{side}"),
                    blink,
                    eye_wide,
                    eye_squint,
                )
            else:
                # Full-height rest retains the original gain response.
                openness = clamp(
                    1.0
                    - blink * settings.blink_gain
                    + 0.2 * eye_wide
                    - 0.08 * eye_squint * (1 - raw_blink)
                )
                eye_open = clamp(openness * settings.eye_open_gain)
            threshold = settings.blink_threshold
            if direct:
                # No closure latch in the middle of the calibrated range.
                result[f"EyeOpen{target_side}"] = eye_open
                self.instant_eye_close[target_side] = False
                force_closed = eye_open <= 0.001
            else:
                # Hysteresis prevents rapid open/closed flip-flopping during laughing squints
                # or sustained closed-eye smiles. Once an eye is clearly closed, require a
                # clearer reopening before releasing it again.
                close_score = max(raw_blink, blink + 0.15 * eye_squint)
                closed_state = self.eye_closed_state.get(target_side, False)
                if closed_state:
                    closed_state = close_score >= threshold * 0.5 and eye_wide < 0.55
                else:
                    closed_state = close_score >= threshold
                self.eye_closed_state[target_side] = closed_state
                force_closed = (
                    raw_blink >= 0.85
                    or (raw_blink >= threshold * 0.9 and smile_squint >= 0.5 and eye_squint >= 0.35)
                    or (
                        closed_state
                        and raw_blink >= threshold * 0.5
                        and smile_squint >= 0.65
                        and eye_squint >= 0.5
                        and eye_wide < 0.35
                    )
                )
                self.instant_eye_close[target_side] = bool(force_closed and smile_squint >= 0.5)
                if force_closed:
                    eye_open = 0.0
                result[f"EyeOpen{target_side}"] = eye_open
                wink_threshold = min(threshold, max(0.40, threshold - 0.08))
                # A single weak sample may be a noisy closed eye. A sustained
                # half-open pose must return to analog tracking after a blink.
                holding = (settings.fast_blink and self.blink_latched.get(target_side)) or (
                    settings.stable_eyelids and self.stable_eye_latched.get(target_side)
                )
                if (
                    settings.resting_open < 1.0
                    and holding
                    and not force_closed
                    and close_score < wink_threshold - 0.01
                ):
                    since = self.partial_reopen_since.setdefault(target_side, now)
                    if now - since >= 0.075:
                        self.blink_latched.pop(target_side, None)
                        self.stable_eye_latched.pop(target_side, None)
                        self.partial_reopen_since.pop(target_side, None)
                else:
                    self.partial_reopen_since.pop(target_side, None)
                if settings.fast_blink:
                    latched = self.blink_latched.get(target_side, False)
                    latched = close_score >= (threshold * 0.65 if latched else threshold)
                    self.blink_latched[target_side] = latched
                    if latched:
                        result[f"EyeOpen{target_side}"] = 0.0
                if settings.stable_eyelids:
                    # A wink often peaks below the bilateral blink coefficient.
                    # The opposite eye is only supporting evidence for ENTRY, never
                    # for release. Do not use it at all when it may be occluded.
                    other = "Right" if side == "Left" else "Left"
                    opposite = calibrated_blink[other]
                    wink = (
                        settings.blink_sync == "never"
                        and self.hidden_eye is None
                        and raw_blink >= wink_threshold
                        and opposite <= 0.32
                        and raw_blink - opposite >= 0.30
                        and (
                            smile_squint < 0.5
                            or raw_blink >= threshold * 0.95
                            or raw_blink - opposite >= 0.50
                        )
                        and eye_wide < 0.55
                    )
                    was_closed = self.stable_eye_latched.get(target_side, False)
                    release_threshold = max(0.08, min(0.40, threshold * 0.55))
                    clearly_reopened = raw_blink <= release_threshold or (
                        eye_wide >= 0.55 and raw_blink <= max(release_threshold, 0.40)
                    )
                    confirmed = (
                        raw_blink >= 0.85
                        or wink
                        or (settings.fast_blink and close_score >= threshold and eye_wide < 0.55)
                    )
                    latched = (not clearly_reopened) if was_closed else confirmed
                    self.stable_eye_latched[target_side] = latched
                    if latched:
                        result[f"EyeOpen{target_side}"] = 0.0
                        force_closed = True  # preserve the intent if this eye becomes hidden
                        if settings.blink_smoothing_ms <= 12 and (wink or was_closed):
                            self.instant_eye_close[target_side] = True
                    elif was_closed and raw_blink <= 0.12 and settings.blink_smoothing_ms <= 12:
                        # Release promptly on a trustworthy open sample. Larger
                        # user-selected smoothing values are still respected.
                        self.instant_eye_close[target_side] = True
            # Downward gaze can weaken the blink coefficient. Require eyelid
            # evidence as well; gaze alone is never sufficient to close an eye.
            if settings.down_blink_assist:
                gaze_index = 1 if side == "Left" else 3
                down = clamp(
                    shape(f"EyeLookDown{side}")
                    - shape(f"EyeLookUp{side}")
                    + settings.gaze_zero[gaze_index]
                )
                context = clamp((down - 0.12) / 0.38)
                if context > 0 and eye_wide < 0.55:
                    self.eye_down_context[target_side] = (now, context)
                previous_down = self.eye_down_context.get(target_side)
                if previous_down is not None and 0 <= now - previous_down[0] <= 0.25:
                    context = max(context, previous_down[1])
                elif previous_down is not None:
                    self.eye_down_context.pop(target_side, None)
                assisted_threshold = min(
                    threshold,
                    max(0.28, threshold - 0.25 * settings.down_blink_assist * context),
                )
                release = self.eye_down_latched.get(target_side)
                if release is not None and (raw_blink < release or eye_wide >= 0.55):
                    self.eye_down_latched.pop(target_side, None)
                    release = None
                if (
                    release is None
                    and context >= 0.2
                    and eye_wide < 0.55
                    and assisted_threshold < threshold
                    and raw_blink >= assisted_threshold
                ):
                    release = max(0.16, assisted_threshold * 0.72)
                    self.eye_down_latched[target_side] = release
                if release is not None:
                    result[f"EyeOpen{target_side}"] = 0.0
                    self.instant_eye_close[target_side] = True
                    force_closed = True
            if settings.eye_occlusion_hold:
                # A visible eye that was fully closed should not reopen halfway
                # merely because head yaw lowered the ARKit blink coefficient.
                previously_closed = self.eye_turn_closed.get(target_side, False)
                turning = abs(camera_yaw) >= 12.0
                clearly_open = raw_blink <= 0.35 or eye_wide >= 0.55
                keep_closed = turning and previously_closed and not clearly_open
                if keep_closed:
                    result[f"EyeOpen{target_side}"] = 0.0
                    self.instant_eye_close[target_side] = True
                self.eye_turn_closed[target_side] = bool(
                    keep_closed
                    or force_closed
                    or (settings.fast_blink and self.blink_latched.get(target_side, False))
                )
            gaze_x, gaze_y = eye_direction(v, side)
            offset = 0 if side == "Left" else 2
            gaze_x -= settings.gaze_zero[offset]
            gaze_y -= settings.gaze_zero[offset + 1]
            if settings.invert_gaze:
                gaze_x = -gaze_x
            result[f"Eye{target_side}X"] = deadzone(
                clamp(gaze_x * settings.eye_gain, -1, 1), settings.gaze_deadzone
            )
            result[f"Eye{target_side}Y"] = deadzone(
                clamp(gaze_y * settings.eye_gain, -1, 1), settings.gaze_deadzone
            )
            result[f"EyeSmile{target_side}"] = clamp(
                settings.smile_gain * shape(f"CheekSquint{side}")
            )

    def _smooth(self, result, settings, held, shape, dt):
        alpha_cache = {}
        for key, value in result.items():
            if held is not None and key in self.eye_memory[held]:
                continue
            # Blinks have an independent time constant; lips retain a short cap.
            tau = settings.smoothing_ms / 1000
            if key.startswith("EyeOpen"):
                tau = settings.blink_smoothing_ms / 1000
                side = key.removeprefix("EyeOpen")
                if (
                    settings.animated_blinks
                    or settings.fast_blink
                    or self.instant_eye_close.get(side, False)
                ):
                    tau = 0
            elif settings.mouth_engine and (
                key.startswith(("Mouth", "LLF", "Jaw", "LipPress"))
                or key in ("CheekPuff", "TongueOut")
            ):
                tau = settings.mouth_smoothing_ms / 1000
            elif key.startswith("Mouth") or key == "CheekPuff":
                tau = min(tau, 0.025)
            if key.startswith("BodyAngle"):
                tau = max(tau, 0.15)
            if settings.face_motion_v2 and not key.startswith("Eye"):
                if key.startswith("Brow"):
                    tau = settings.brow_smoothing_ms / 1000
                result[key] = apply_face(
                    self.motion_filter,
                    key,
                    value,
                    self.previous.get(key),
                    dt,
                    tau,
                    settings.motion_adaptation,
                    closing=key == "MouthOpen" and value < 0.08 and shape("MouthClose") > 0.65,
                )
                continue
            if settings.studio_motion and not key.startswith("EyeOpen"):
                gaze = key in ("EyeLeftX", "EyeLeftY", "EyeRightX", "EyeRightY")
                if gaze:
                    tau = settings.gaze_smoothing_ms / 1000
                result[key] = self.motion_filter.apply_studio(
                    key,
                    value,
                    self.previous.get(key),
                    dt,
                    tau,
                    settings.gaze_stability if gaze else 0.0,
                )
                continue
            if settings.advanced_filter and not key.startswith("EyeOpen"):
                result[key] = self.motion_filter.apply(key, value, self.previous.get(key), dt, tau)
                continue
            if (
                settings.adaptive_smoothing
                and key in self.previous
                and not key.startswith("EyeOpen")
            ):
                scale = 30 if key.startswith("FaceAngle") else 1
                tau /= 1 + 8 * abs(value - self.previous[key]) / scale
            if dt is not None and tau > 0 and key in self.previous:
                alpha = alpha_cache.get(tau)
                if alpha is None:
                    alpha = alpha_cache[tau] = -math.expm1(-dt / tau)
                result[key] = self.previous[key] + alpha * (value - self.previous[key])

    def _finish_eyes(
        self, result, settings, held, direct, dt, now, yaw, camera_yaw, calibrated_blink
    ):
        if settings.eye_occlusion_hold:
            for side in ("Left", "Right"):
                if side == self.hidden_eye:
                    continue
                suffix = side[0]
                keys = (
                    f"EyeOpen{side}",
                    f"Eye{side}X",
                    f"Eye{side}Y",
                    f"EyeSmile{side}",
                    f"EyeSquint{suffix}",
                    f"Eye_Squint_{suffix}",
                )
                memory = {k: result[k] for k in keys if k in result}
                # A confirmed closure may still be in the smoothing tail; keep
                # the actual closed intent when the eye becomes occluded.
                if self.eye_turn_closed.get(side, False):
                    memory[f"EyeOpen{side}"] = 0.0
                self.eye_memory[side] = memory
        follow_visible = (
            direct and settings.blink_sync == "always" and not settings.eye_occlusion_hold
        )
        if not follow_visible or dt is None or dt < 0 or dt > 0.25:
            self.turn_closed_side = None
        if settings.blink_sync == "always" and held is None:
            openness = (
                min(result["EyeOpenLeft"], result["EyeOpenRight"])
                if settings.fast_blink or settings.animated_blinks
                else (result["EyeOpenLeft"] + result["EyeOpenRight"]) / 2
            )
            if follow_visible:
                openness = self._turned_lids(
                    settings, camera_yaw, calibrated_blink, result, openness
                )
            result["EyeOpenLeft"] = result["EyeOpenRight"] = openness
        elif (
            not settings.eye_occlusion_hold
            and settings.blink_sync == "when_turning"
            and abs(math.degrees(yaw)) >= 15
        ):
            # ARKit provides no per-eye confidence. Prefer the more open eye to
            # suppress false closure from the partially occluded eye when turning.
            openness = max(result["EyeOpenLeft"], result["EyeOpenRight"])
            result["EyeOpenLeft"] = result["EyeOpenRight"] = openness
        self.previous = result.copy()
        if settings.animated_blinks:
            return self.eyelids.apply(
                result,
                settings,
                now,
                held,
                sync=settings.blink_sync == "always" and held is None,
            )
        self.eyelids.reset()
        return result
