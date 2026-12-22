"""Opt-in mapping-tick recorder and offline comparison. No images or network IDs."""

import time
from dataclasses import asdict
from pathlib import Path

from tracking_lab import Recorder, load, summary, transitions

CHANNELS = (
    "EyeOpenLeft",
    "EyeOpenRight",
    "EyeLeftX",
    "EyeRightX",
    "EyeLeftY",
    "EyeRightY",
    "MouthOpen",
    "MouthSmile",
    "FaceAngleX",
    "FaceAngleY",
    "FaceAngleZ",
)
MAX_SECONDS = 60


def checkpoint(mapper):
    return dict(
        eyelids=mapper.eyelids.checkpoint(),
        previous=mapper.previous.copy(),
        last_time=mapper.last_time,
        blink_latched=mapper.blink_latched.copy(),
        partial_reopen_since=mapper.partial_reopen_since.copy(),
        stable_eye_latched=mapper.stable_eye_latched.copy(),
        stable_eye_config=mapper.stable_eye_config,
        raw=mapper.motion_filter.raw.copy(),
        velocity=mapper.motion_filter.velocity.copy(),
        eye_closed_state=mapper.eye_closed_state.copy(),
        instant_eye_close=mapper.instant_eye_close.copy(),
        eye_memory={k: v.copy() for k, v in mapper.eye_memory.items()},
        eye_turn_closed=mapper.eye_turn_closed.copy(),
        hidden_eye=mapper.hidden_eye,
        turn_closed_side=mapper.turn_closed_side,
        eye_down_context=mapper.eye_down_context.copy(),
        eye_down_latched=mapper.eye_down_latched.copy(),
        eye_hold_config=mapper.eye_hold_config,
    )


def _eye_config(items):
    # JSON represents per-eye calibration pairs as lists. Older checkpoints
    # only stored blink_zero and blink_closed.
    result = tuple(tuple(x) if isinstance(x, list) else x for x in items)
    if sum(isinstance(x, tuple) for x in result) == 2:
        result += ((0.0, 0.0), (0.0, 0.0))
    return result


def restore(mapper, state):
    mapper.reset()
    mapper.eyelids.restore(state.get("eyelids", {}))
    mapper.previous = dict(state["previous"])
    mapper.last_time = state["last_time"]
    mapper.blink_latched = dict(state["blink_latched"])
    mapper.partial_reopen_since = dict(state.get("partial_reopen_since", {}))
    mapper.stable_eye_latched = dict(state.get("stable_eye_latched", {}))
    stable = state.get("stable_eye_config")
    if stable is not None:
        mapper.stable_eye_config = _eye_config(stable)
    mapper.motion_filter.raw = dict(state["raw"])
    mapper.motion_filter.velocity = dict(state["velocity"])
    mapper.eye_closed_state = dict(state.get("eye_closed_state", {}))
    mapper.instant_eye_close = dict(state.get("instant_eye_close", {}))
    mapper.eye_memory = {k: dict(v) for k, v in state.get("eye_memory", {}).items()}
    mapper.eye_turn_closed = dict(state.get("eye_turn_closed", {}))
    mapper.eye_down_context = {
        k: tuple(v) for k, v in state.get("eye_down_context", {}).items()
    }
    mapper.eye_down_latched = dict(state.get("eye_down_latched", {}))
    mapper.hidden_eye = state.get("hidden_eye")
    mapper.turn_closed_side = state.get("turn_closed_side")
    config = state.get("eye_hold_config")
    if config is not None:
        mapper.eye_hold_config = _eye_config(config)


class MappingCapture:
    def __init__(self, path):
        self.recorder = Recorder(path)
        self.path = Path(path)
        self.started = time.monotonic()
        self.frames = 0
        self.settings = None
        self.neutral = False
        self.expired = False

    def before(self, mapper, settings, frame, now, received):
        if now - self.started >= MAX_SECONDS or self.frames >= 7200:
            self.expired = True
            return None
        context = {
            "map_time": now,
            "source_frame": frame.frame_number,
            "demo": settings.demo,
            "frame_age_ms": max(0.0, (now - received) * 1000),
        }
        if self.frames == 0 or mapper.last_time is None:
            context["checkpoint"] = checkpoint(mapper)
        if settings != self.settings:
            context["settings"] = asdict(settings)
        return context

    def after(self, context, settings, raw, output, elapsed):
        if context is not None and self.recorder.frame(
            raw, output, elapsed, context=context
        ):
            self.frames += 1
            self.settings = settings

    def mark_neutral(self):
        new = not self.neutral
        if self.recorder.mark("neutral_start" if new else "neutral_end"):
            self.neutral = new

    def close(self):
        if self.neutral:
            self.recorder.mark("neutral_end")
        self.recorder.close()


def replay_mapping(rows, candidate=None):
    # Local import avoids a cycle while bridge imports MappingCapture.
    from bridge import FaceFrame, Mapper, Settings

    mapper = Mapper()
    settings = None
    if not rows or rows[-1].get("type") != "end" or rows[-1].get("dropped") != 0:
        raise ValueError(
            "Trace incomplete or dropped samples; record again for a fair replay."
        )
    if candidate is not None:
        candidate.validate()
    for row in rows:
        if row.get("type") != "frame":
            yield row
            continue
        c = row["context"]
        if "settings" in c:
            settings = Settings(
                **(
                    {
                        "eye_occlusion_hold": False,
                        "down_blink_assist": 0.0,
                        "stable_eyelids": False,
                    }
                    | c["settings"]
                )
            )
            settings.validate()
        if "checkpoint" in c:
            restore(mapper, c["checkpoint"])
        if settings is None:
            raise ValueError("Trace missing initial settings")
        frame = FaceFrame("", "", row["raw"], "replay", c["source_frame"])
        start = time.perf_counter_ns()
        output = mapper.map(frame, candidate or settings, c["map_time"])
        yield dict(
            row, output=output, processing_ms=(time.perf_counter_ns() - start) / 1e6
        )


def evaluate(path, candidate):
    path = Path(path)
    rows = load(path)
    captured = [r for r in rows if r.get("type") == "frame"]
    if not captured:
        raise ValueError("No mapping ticks captured. Start tracking and record again.")
    baseline = list(replay_mapping(rows))
    changed = list(replay_mapping(rows, candidate))
    old = [r for r in baseline if r.get("type") == "frame"]
    error = max(
        (
            abs(v - b["output"][k])
            for a, b in zip(captured, old)
            for k, v in a["output"].items()
            if k in b["output"]
        ),
        default=0,
    )
    same_keys = all(
        a["output"].keys() == b["output"].keys() for a, b in zip(captured, old)
    )
    if error > 1e-9 or not same_keys:
        raise ValueError(
            "Recorded baseline could not be reproduced by this engine version."
        )

    def stats(data, settings=None):
        info = summary(data, CHANNELS)
        info["blink"] = {}
        # Crossings use raw ARKit coefficients, not calibrated physical ground truth.
        for side in ("Left", "Right"):
            source = (
                ("Right" if side == "Left" else "Left")
                if settings and settings.swap_eyes
                else side
            )
            info["blink"][side] = {
                d: transitions(data, "EyeBlink" + source, "EyeOpen" + side, direction=d)
                for d in ("close", "open")
            }
        return info

    first_settings = next(
        r["context"]["settings"] for r in captured if "settings" in r["context"]
    )
    from bridge import Settings

    # Avoid misleading blink stats if eye assignment changed during capture.
    swaps = {
        r["context"]["settings"]["swap_eyes"]
        for r in captured
        if "settings" in r["context"]
    }
    a = stats(rows, Settings(**first_settings))
    b = stats(changed, candidate)
    if len(swaps) > 1:
        a["blink"] = None
    return {
        "mapping_ticks": len(captured),
        "demo_ticks": sum(r["context"]["demo"] for r in captured),
        "baseline_max_error": error,
        "baseline": a,
        "candidate": b,
        "candidate_settings": asdict(candidate),
        "notes": "Mapping ticks, not unique phone packets. Outputs before recovery blend and VTS injection. Blink lag is a raw threshold proxy, not camera-to-screen latency. Candidate reuses captured initial filter state and reset boundaries. Neutral jitter requires marked intervals.",
    }
