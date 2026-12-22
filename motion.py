"""Optional velocity-adaptive motion filtering (no camera or network access)."""

import math


class MotionFilter:
    def __init__(self):
        self.raw = {}
        self.velocity = {}

    def reset(self):
        self.raw.clear()
        self.velocity.clear()

    def apply(self, key, value, previous, dt, tau):
        scale = 30.0 if key.startswith("FaceAngle") else 1.0
        old = self.raw.get(key, value)
        self.raw[key] = value
        if dt is None or dt <= 0 or dt > 0.25 or tau <= 0 or previous is None:
            self.velocity[key] = 0.0
            return value if dt is None or dt > 0.25 or tau <= 0 or previous is None else previous
        speed = abs(value - old) / scale / dt
        a = -math.expm1(-dt / 0.035)
        velocity = self.velocity.get(key, 0.0) + a * (speed - self.velocity.get(key, 0.0))
        self.velocity[key] = velocity
        # Strong smoothing at rest; quick response during purposeful movement.
        effective = tau / (1 + min(12.0, 3 * velocity + 5 * abs(value - previous) / scale))
        return previous + (-math.expm1(-dt / effective)) * (value - previous)

    def apply_studio(self, key, value, previous, dt, tau, stability=0.0):
        """Separate gaze/face response; bounded speed adaptation with a soft rest zone."""
        scale = 30.0 if key.startswith(("FaceAngle", "BodyAngle")) else 1.0
        old = self.raw.get(key, value)
        self.raw[key] = value
        if dt is None or dt > 0.25 or previous is None or tau <= 0:
            self.velocity[key] = 0.0
            return value
        if dt <= 0:
            return previous
        velocity = self.velocity.get(key, 0.0)
        velocity += -math.expm1(-dt / 0.05) * (min(30.0, abs(value - old) / scale / dt) - velocity)
        self.velocity[key] = velocity
        error = value - previous
        # Smooth tiny gaze noise, but never apply a static deadzone to absolute gaze.
        if stability and abs(error) < stability:
            error *= (abs(error) / stability) ** 2
        response = min(10.0, 2.5 * velocity + 7 * abs(error) / scale)
        # Body motion should stay slower than head motion even during fast turns.
        if key.startswith("BodyAngle"):
            response = min(response, 1.5)
        effective = max(0.008, tau / (1 + response))
        return previous + (-math.expm1(-dt / effective)) * error


def deadzone(value, radius):
    if abs(value) <= radius:
        return 0.0
    return math.copysign((abs(value) - radius) / (1 - radius), value)


def recovery_blend(origin, target, elapsed, duration):
    if duration <= 0 or elapsed >= duration:
        return target.copy()
    t = max(0.0, elapsed / duration)
    t = t * t * (3 - 2 * t)
    # Never delay a blink while reacquiring the head pose.
    return {
        k: v if k.startswith("EyeOpen") else origin.get(k, v) + (v - origin.get(k, v)) * t
        for k, v in target.items()
    }


def apply_face(filter, key, value, previous, dt, tau, strength, closing=False):
    """Region-aware adaptive filter. Small noise cannot trigger the fast path."""
    old = filter.raw.get(key, value)
    filter.raw[key] = value
    if dt is None or dt > 0.25 or previous is None or tau <= 0:
        filter.velocity[key] = 0.0
        return value
    if dt <= 0:
        return previous
    scale = 30.0 if key.startswith(("FaceAngle", "BodyAngle")) else 1.0
    if key.startswith("BodyAngle"):
        noise, gain, floor, cap = 0.004, 0.7, 0.065, 2.0
    elif key.startswith("FaceAngle"):
        noise, gain, floor, cap = 0.006, 2.4, 0.012, 10.0
    elif key.startswith("Brow"):
        noise, gain, floor, cap = 0.018, 1.8, 0.015, 7.0
    elif key in ("MouthOpen", "JawOpen", "LLFLipSeal"):
        noise, gain, floor, cap = 0.009, 3.5, 0.006, 12.0
    else:
        noise, gain, floor, cap = 0.014, 2.6, 0.009, 9.0
    speed = min(30.0, abs(value - old) / scale / dt)
    velocity = filter.velocity.get(key, 0.0)
    velocity += -math.expm1(-dt / 0.045) * (speed - velocity)
    filter.velocity[key] = velocity
    error = value - previous
    magnitude = abs(error) / scale
    intent = min(1.0, magnitude / (noise * 3))
    response = min(cap, gain * velocity * intent + 9 * magnitude)
    effective = max(
        min(tau, floor), tau * (1 + 1.6 * strength * (1 - intent)) / (1 + strength * response)
    )
    if closing and value < previous:
        effective = min(effective, 0.012)
    return previous + (-math.expm1(-dt / effective)) * error


def face_recovery(target, elapsed, duration):
    if duration <= 0 or elapsed >= duration:
        return target.copy()
    t = max(0.0, elapsed / duration)
    t = t * t * (3 - 2 * t)
    result = {}
    for k, v in target.items():
        neutral = 0.5 if k in ("Brows", "BrowLeftY", "BrowRightY") else 0.0
        result[k] = v if k.startswith("Eye") else neutral + (v - neutral) * t
    return result
