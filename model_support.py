"""Post-map motion and optional model configuration changes."""

import hashlib
import json
import math
import os
import tempfile
from collections import Counter
from pathlib import Path

from safe_files import atomic_write, bounded_bytes, parse_json, read_json, write_json


def valid_action(value):
    return isinstance(value, str) and 0 < len(value) <= 256 and value.isprintable()


def expressions(data, model_id):
    if not model_id or not data.get("modelLoaded") or data.get("modelID") != model_id:
        return ()
    names = [
        h["name"]
        for h in data.get("availableHotkeys", [])
        if isinstance(h, dict)
        and h.get("type") == "ToggleExpression"
        and h.get("hotkeyID")
        and valid_action(h.get("name"))
        and h["name"] != "Off"
    ]
    frequencies = Counter(names)
    return tuple(n for n in names if frequencies[n] == 1)


INPUTS = {
    **{"LLFBrow" + s: (0.0, 1.0, 0.5) for s in ("Left", "Right")},
    **{"LLFBody" + a: (-30.0, 30.0, 0.0) for a in "XYZ"},
}
LINKS = {
    "ParamBrowLY": ("Brows", "LLFBrowLeft"),
    "ParamBrowLForm": ("Brows", "LLFBrowLeft"),
    "ParamBrowRY": ("Brows", "LLFBrowRight"),
    "ParamBrowRForm": ("Brows", "LLFBrowRight"),
    "ParamBodyAngleY": ("FaceAngleY", "LLFBodyY"),
    "ParamBodyAngleX": ("FaceAngleX", "LLFBodyX"),
    "ParamBodyAngleZ": ("FaceAngleZ", "LLFBodyZ"),
    "ParamBodyAngledunqi": ("FaceAngleY", "LLFBodyY"),
    "ParamBodyAngleY3": ("FaceAngleY", "LLFBodyY"),
}


def norm(key):
    return str(key).lower().replace("_", "").removeprefix("param")


def _receipt(path):
    return path.with_name(path.name + ".mimovira-links.json")


def _fingerprint(item):
    return hashlib.sha256(json.dumps(item, sort_keys=True, allow_nan=False).encode()).hexdigest()


def _history(path, doc):
    receipt = _receipt(path)
    if not receipt.exists() and not receipt.is_symlink():
        return {}
    if receipt.is_symlink():
        raise ValueError("Invalid model link record.")
    saved = read_json(receipt, 65536)
    if (
        not isinstance(saved, dict)
        or saved.get("schema") != 1
        or not isinstance(saved.get("rows"), dict)
    ):
        raise ValueError("Invalid model link record.")
    if saved.get("model") != _fingerprint(doc.get("ModelID")):
        return {}
    return saved["rows"]


def plan(path, undo=False):
    path = Path(path)
    if path.is_symlink():
        raise ValueError("Choose the original model file.")
    raw = bounded_bytes(path)
    doc = parse_json(raw)
    rows = doc.get("ParameterSettings") if isinstance(doc, dict) else None
    if not isinstance(rows, list) or not all(isinstance(x, dict) for x in rows):
        raise ValueError("Missing VTS mappings.")
    if not valid_action(doc.get("ModelID")):
        raise ValueError("The model ID is missing. Automatic links need an identifiable model.")
    known = {norm(output): pair for output, pair in LINKS.items()}
    counts = Counter(norm(row.get("OutputLive2D")) for row in rows)
    changes = []
    history = _history(path, doc) if undo else {}
    for row in rows:
        output = row.get("OutputLive2D", "")
        key = norm(output)
        if key not in known or counts[key] != 1:
            continue
        old, new = known[key]
        if undo:
            if history.get(key) != _fingerprint(row):
                continue
            old, new = new, old
        if row.get("Input") == old:
            changes.append(f"{output}: {old} -> {new}")
            row["Input"] = new
    return raw, doc, changes


def patch_model(path, undo=False, expected=None):
    path = Path(path)
    raw, doc, changes = plan(path, undo)
    if expected is not None and expected != raw:
        raise ValueError("Settings changed. Review the links again.")
    if not changes:
        return None
    encoded = json.dumps(doc, ensure_ascii=False, indent=4, allow_nan=False).encode()
    with tempfile.NamedTemporaryFile(
        prefix="Mimovira-", suffix=".bak", dir=path.parent, delete=False
    ) as f:
        backup = Path(f.name)
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())
    if not undo:
        before = parse_json(raw)
        owned = _history(path, doc)
        for prior, updated in zip(before["ParameterSettings"], doc["ParameterSettings"]):
            if prior != updated:
                owned[norm(updated["OutputLive2D"])] = _fingerprint(updated)
        record = {"schema": 1, "model": _fingerprint(doc["ModelID"]), "rows": owned}
    if bounded_bytes(path) != raw:
        raise ValueError("File changed during setup. Close VTube Studio and retry.")
    atomic_write(path, encoded)
    try:
        if undo:
            _receipt(path).unlink(missing_ok=True)
        else:
            write_json(_receipt(path), record)
    except (OSError, ValueError):
        if bounded_bytes(path) == encoded:
            atomic_write(path, raw)
        raise
    return backup


def register_inputs(client, parameters, owner, log):
    existing = {p["name"]: p for p in parameters.get("customParameters", [])}
    result = {}
    for name, (lo, hi, neutral) in INPUTS.items():
        prev = existing.get(name)
        if prev and prev.get("addedBy") != owner:
            log(name + " belongs to another plugin. Skipped.")
            continue
        if not prev or (prev.get("min"), prev.get("max")) != (lo, hi):
            try:
                client.request(
                    "ParameterCreationRequest",
                    dict(
                        parameterName=name,
                        explanation="Independent body and brow motion",
                        min=lo,
                        max=hi,
                        defaultValue=neutral,
                    ),
                )
            except RuntimeError as exc:
                log(f"{name} registration failed: {exc}")
                continue
        result[name] = (lo, hi)
    return result


class Motion:
    def __init__(self):
        self.body = {}
        self.last = None
        self.armed = False
        self.intent = None
        self.cooldown = 0.0
        self.source = None

    def process(self, values, settings, now, received):
        if not values:
            self.__init__()
            return values, None
        out = values.copy()
        dt = now - self.last if self.last is not None else 1.0
        self.last = now
        for axis in "XYZ":
            key = "FaceAngle" + axis
            if key not in values:
                continue
            if settings.independent_inputs:
                weight = (
                    min(1.0, settings.body_follow * 4)
                    if settings.body_follow <= 0.2
                    else 0.8 + 0.25 * (settings.body_follow - 0.2)
                )
                target = out[key] * weight
                amount = 1.0 if dt > 0.25 else -math.expm1(-max(0.0, dt) / 0.12)
                previous = self.body.get(axis, target)
                self.body[axis] = previous + amount * (target - previous)
                out["LLFBody" + axis] = self.body[axis]
        if settings.independent_inputs:
            for side in ("Left", "Right"):
                source = ("Right" if side == "Left" else "Left") if settings.swap_brows else side
                out["LLFBrow" + side] = values.get("Brow" + source + "Y", 0.5)
        else:
            self.body.clear()
        return out, self.gesture(values, settings, now, received)

    def gesture(self, v, s, now, received):
        if (
            s.demo
            or received is None
            or now - received > 0.15
            or (self.source is not None and received - self.source > 0.15)
        ):
            self.intent = self.source = None
            self.armed = False
            return None
        if self.source == received:
            return None
        self.source = received
        tilt = abs(v.get("FaceAngleZ", 0) - s.roll_offset)
        brows = min(v.get("BrowLeftY", 0.5), v.get("BrowRightY", 0.5))
        if tilt < 10 and brows < 0.65:
            self.armed = True
        name = (
            s.raise_action
            if brows >= 0.78 and tilt < 10
            else s.tilt_action
            if tilt >= 18 and brows < 0.65
            else "Off"
        )
        if not self.armed or now < self.cooldown or name == "Off":
            self.intent = None
        elif name != self.intent:
            self.intent, self.start = name, now
        elif now - self.start >= 0.65:
            self.armed, self.intent, self.cooldown = False, None, now + 1.5
            return name
        return None


def toggle(client, name, model_id):
    data = client.request("HotkeysInCurrentModelRequest", {}, timeout=0.6)
    if name not in expressions(data, model_id):
        raise ValueError("Model changed or expression unavailable: " + name)
    action = next(
        h
        for h in data["availableHotkeys"]
        if isinstance(h, dict)
        and h.get("type") == "ToggleExpression"
        and h.get("name") == name
        and h.get("hotkeyID")
    )
    client.request("HotkeyTriggerRequest", {"hotkeyID": action["hotkeyID"]}, timeout=0.6)
