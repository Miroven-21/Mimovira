"""Play the model's converted curves through ordinary tracking inputs."""

import math

from safe_files import read_json

KEYS = {"FaceAngleX", "FaceAngleY", "FaceAngleZ", "EyeOpenLeft", "EyeOpenRight", "MouthOpen"}


def cubic(a, b, c, d, t):
    u = 1 - t
    return u * u * u * a + 3 * u * t * (u * b + t * c) + t * t * t * d


def sample(points, seconds):
    for i in range(0, len(points) - 1, 3):
        a, b, c, d = points[i : i + 4]
        if seconds > d[0]:
            continue
        low, high = 0.0, 1.0
        for _ in range(18):
            t = (low + high) * 0.5
            if cubic(a[0], b[0], c[0], d[0], t) < seconds:
                low = t
            else:
                high = t
        return cubic(a[1], b[1], c[1], d[1], (low + high) * 0.5)
    return points[-1][1]


class SleepClip:
    def __init__(self, path):
        doc = read_json(path, 512_000)
        self._build(doc)

    @classmethod
    def from_data(cls, doc):
        obj = cls.__new__(cls)
        obj._build(doc)
        return obj

    def _build(self, doc):
        self.duration = float(doc["duration"])
        tracks = doc["channels"]
        if not 0.1 <= self.duration <= 60 or set(tracks) != KEYS:
            raise ValueError("Invalid sleep motion")
        for key, points in tracks.items():
            if (
                not 4 <= len(points) <= 301
                or (len(points) - 1) % 3
                or points[0][0] != 0
                or points[-1][0] != self.duration
            ):
                raise ValueError("Invalid sleep curve")
            prev = -1
            for x, y in points:
                if not prev <= x <= self.duration or not math.isfinite(y) or abs(y) > 30:
                    raise ValueError("Invalid control point")
                prev = x
        # Sample once at startup. The streaming loop only interpolates two frames.
        n = round(self.duration * 60)
        self.frames = [
            {k: sample(p, i * self.duration / n) for k, p in tracks.items()} for i in range(n)
        ]

    def at(self, seconds):
        f = (seconds % self.duration) / self.duration * len(self.frames)
        i = int(f)
        a, b = self.frames[i % len(self.frames)], self.frames[(i + 1) % len(self.frames)]
        return {k: v + (b[k] - v) * (f - i) for k, v in a.items()}


class Playback:
    def __init__(self, clip):
        self.clip = clip
        self.sleeping = False
        self.previous = {}
        self.origin = None
        self.started = 0.0

    def apply(self, live, asleep, now):
        if self.clip is None:
            return live
        if self.sleeping != asleep:
            self.sleeping = asleep
            self.origin = self.previous
            self.started = now
        elapsed = max(0.0, now - self.started)
        if asleep:
            result = self.clip.at(elapsed)
            result.update(
                Brows=0.5,
                BrowLeftY=0.5,
                BrowRightY=0.5,
                EyeSmileLeft=0.0,
                EyeSmileRight=0.0,
                MouthSmile=0.0,
                MouthX=0.0,
                JawOpen=result["MouthOpen"],
            )
        else:
            result = live
        if not result:
            self.origin = None
        if self.origin:
            u = min(1.0, elapsed / (0.45 if asleep else 0.28))
            if u < 1.0:
                a = u * u * (3.0 - 2.0 * u)
                result = {
                    k: self.origin.get(k, v) + (v - self.origin.get(k, v)) * a for k, v in result.items()
                }
            else:
                self.origin = None
        self.previous = result
        return result
