"""Frame-rate independent eyelid animation, separate from blink detection."""

from dataclasses import asdict, dataclass, replace
from math import expm1


@dataclass
class Lid:
    value: float
    time: float
    phase: str = "track"
    start: float = 0.0
    origin: float = 0.0
    goal: float = 1.0

    def advance(self, target, now, close, reopen, hold, partial, frozen=False):
        dt = now - self.time
        self.time = now
        if frozen:
            self.phase = "track"
            return self.value
        if dt < 0 or dt > 0.25:
            self.phase, self.value = "track", target
            return self.value
        closed = target <= 0.001
        # Finish even a one-sample blink; opening cannot cancel a closure.
        if closed and self.phase not in ("closing", "hold"):
            if self.value <= 0.001:
                self.phase, self.start, self.value = "hold", now, 0.0
            else:
                self.phase, self.start, self.origin = "closing", now, self.value
        if self.phase == "closing":
            t = min(1.0, max(0.0, (now - self.start) / close))
            self.value = self.origin * (1 - t * t * (3 - 2 * t))
            if t >= 1:
                self.phase, self.start, self.value = "hold", now, 0.0
            return self.value
        if self.phase == "hold":
            if closed or now - self.start < hold:
                return 0.0
            self.phase, self.start, self.origin, self.goal = "opening", now, self.value, target
        if self.phase == "opening":
            # Follow the evolving open-eye target without restarting the easing.
            self.goal += -expm1(-dt / 0.025) * (target - self.goal)
            t = min(1.0, max(0.0, (now - self.start) / reopen))
            self.value = self.origin + (self.goal - self.origin) * t * t * (3 - 2 * t)
            if t >= 1:
                self.phase = "track"
            return self.value
        # Analog half-lids and squints retain continuous control, no blink latch.
        diff = target - self.value
        if abs(diff) <= 0.004:
            return self.value
        self.value += (-expm1(-dt / partial) if partial > 0 else 1.0) * diff
        return self.value


class Eyelids:
    def __init__(self):
        self.lids = {}

    def reset(self):
        self.lids.clear()

    def checkpoint(self):
        return {key: asdict(lid) for key, lid in self.lids.items()}

    def restore(self, state):
        self.lids = {key: Lid(**value) for key, value in state.items()}

    def apply(self, values, settings, now, held=None, sync=False):
        # Rejoin on a common animation phase when sync is switched on or an
        # occluded eye becomes visible; otherwise identical targets can animate
        # independently until the next complete blink.
        if sync and len(self.lids) == 2 and self.lids["Left"] != self.lids["Right"]:
            leader = min(
                self.lids.values(), key=lambda lid: (lid.value, lid.phase not in ("closing", "hold"))
            )
            self.lids = {"Left": replace(leader), "Right": replace(leader)}
        for side in ("Left", "Right"):
            key = "EyeOpen" + side
            target = values[key]
            if side not in self.lids:
                self.lids[side] = Lid(target, now)
            else:
                values[key] = self.lids[side].advance(
                    target,
                    now,
                    settings.blink_close_ms / 1000,
                    settings.blink_open_ms / 1000,
                    settings.blink_hold_ms / 1000,
                    settings.blink_smoothing_ms / 1000,
                    frozen=side == held,
                )
        return values
