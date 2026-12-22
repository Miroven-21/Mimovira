"""Local tracking-loss motion import. No filesystem access beyond the chosen model folder."""

import hashlib
import math
from pathlib import Path

from safe_files import read_json
from sleep_motion import KEYS, SleepClip


def filename(model_id):
    return "sleep-" + hashlib.sha256(model_id.lower().encode()).hexdigest() + ".json"


class Rest:
    def at(self, seconds):
        p = 2 * math.pi * seconds / 5
        return dict(
            EyeOpenLeft=0.0,
            EyeOpenRight=0.0,
            MouthOpen=0.0,
            FaceAngleX=0.0,
            FaceAngleY=-9.0 + 1.1 * math.sin(p),
            FaceAngleZ=8.0 + 0.6 * math.cos(p),
        )


REST = Rest()


def load(storage, model_id):
    if not model_id:
        return REST
    path = storage.directory / filename(model_id)
    if path.is_file():
        return SleepClip(path)
    return REST


def read(path):
    if path.stat().st_size > 8_000_000:
        raise ValueError("Motion or settings file too large.")
    doc = read_json(path, 8_000_000)
    if not isinstance(doc, dict):
        raise ValueError("Invalid model file.")
    return doc


def prepare_motion(path, expected):
    path = Path(path).resolve()
    doc = read(path)
    key = doc.get("ModelID")
    if not expected or not isinstance(key, str) or key.lower() != expected.lower():
        raise ValueError("Choose the .vtube.json of the currently loaded model.")
    ref = doc["FileReferences"].get("IdleAnimationWhenTrackingLost")
    if not isinstance(ref, str) or not ref.lower().endswith(".motion3.json"):
        raise ValueError("This model has no tracking-loss motion. Use the built-in sleep instead.")
    rel = Path(ref.replace(chr(92), "/"))
    if rel.is_absolute() or rel.drive or ".." in rel.parts or ":" in ref:
        raise ValueError("Motion must be inside the model folder.")
    motion = (path.parent / rel).resolve()
    if path.parent not in motion.parents:
        raise ValueError("Motion must be inside the model folder.")
    data = read(motion)
    duration = float(data["Meta"]["Duration"])
    if not 0.1 <= duration <= 60:
        raise ValueError("Unsupported duration.")
    mapped = {}
    for row in doc["ParameterSettings"]:
        if row.get("Input") in KEYS:
            mapped.setdefault(row["OutputLive2D"], []).append(row)
    channels = {}
    for curve in data["Curves"]:
        rows = mapped.get(curve.get("Id"), [])
        if curve.get("Target") != "Parameter" or len(rows) != 1:
            continue
        row = rows[0]
        name = row["Input"]
        if name in channels:
            raise ValueError("Several curves drive the same input: " + name)
        lo, hi = row["InputRangeLower"], row["InputRangeUpper"]
        a, b = row["OutputRangeLower"], row["OutputRangeUpper"]
        if a == b or lo == hi:
            continue

        def convert(y, lo=lo, hi=hi, a=a, b=b):
            if not math.isfinite(y):
                raise ValueError("Invalid motion value.")
            v = lo + (y - a) * (hi - lo) / (b - a)
            return max(min(lo, hi), min(max(lo, hi), v))

        seq = curve["Segments"]
        if not isinstance(seq, list) or not 2 <= len(seq) <= 702:
            raise ValueError("Unsupported curve size.")
        pts = [[seq[0], convert(seq[1])]]
        if seq[0] > 0:
            pts = [[0, pts[0][1]]] * 3 + pts
        i = 2
        while i < len(seq):
            typ = seq[i]
            if typ == 1:
                pts.extend([[seq[j], convert(seq[j + 1])] for j in (i + 1, i + 3, i + 5)])
                i += 7
            elif typ == 0:
                x, y = pts[-1]
                t, v = seq[i + 1], convert(seq[i + 2])
                pts.extend([[x + (t - x) * f, y + (v - y) * f] for f in (1 / 3, 2 / 3)])
                pts.append([t, v])
                i += 3
            else:
                raise ValueError("Unsupported step curve. Keep the current sleep motion.")
        if pts[-1][0] < duration:
            pts.extend([[duration, pts[-1][1]]] * 3)
        channels[name] = pts
    if not channels:
        raise ValueError("No mapped head, eye or mouth curves found.")
    count = len(channels)
    for k in KEYS - channels.keys():
        channels[k] = [[0, 0], [0, 0], [duration, 0], [duration, 0]]
    converted = dict(duration=duration, channels=channels)
    clip = SleepClip.from_data(converted)
    return clip, count, converted


def import_motion(storage, path, expected):
    clip, count, converted = prepare_motion(path, expected)
    storage._write(filename(expected), converted)
    return clip, count
