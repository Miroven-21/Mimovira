"""Read-only heuristic inspection of Live2D output parameter IDs."""

import re
from dataclasses import dataclass

FEATURES = {
    "MouthX": ("MouthX", "MouthPositionX"),
    "MouthPucker": ("MouthPucker", "MouthPuckerWiden"),
    "MouthFunnel": ("MouthFunnel",),
    "MouthShrug": ("MouthShrug", "MouthShrugUpper", "MouthShrugLower"),
    "MouthPressLip": ("MouthPressLip", "MouthPressLipOpen", "LipPressOpen", "LipPress"),
    "TongueOut": ("TongueOut", "Tongue"),
    "CheekPuff": ("CheekPuff",),
    "EyeSquintL": ("EyeSquintL", "EyeSquintLeft"),
    "EyeSquintR": ("EyeSquintR", "EyeSquintRight"),
    "BrowInnerUp": ("BrowInnerUp",),
}


def normalize(value):
    return re.sub(r"[^a-z0-9]", "", value.lower()).removeprefix("param")


@dataclass(frozen=True)
class Compatibility:
    status: str = "Waiting for scan"
    model: str = ""
    model_id: str = ""
    matches: tuple = ()
    count: int = 0
    note: str = ""


def inspect_model(data):
    if data.get("modelLoaded") is False:
        return Compatibility("No model loaded")
    if data.get("modelLoaded") is not True or not isinstance(data.get("parameters"), list):
        return Compatibility("Unknown", note="Model information unavailable")
    ids = [
        p["name"] for p in data["parameters"] if isinstance(p, dict) and isinstance(p.get("name"), str)
    ]
    matches = tuple(
        (key, tuple(i for i in ids if normalize(i) in {normalize(a) for a in aliases}))
        for key, aliases in FEATURES.items()
    )
    found = sum(bool(ids) for _, ids in matches)
    status = (
        "All listed features detected"
        if found == len(FEATURES)
        else "Partial support detected"
        if found
        else "Standard / unknown model"
    )
    return Compatibility(
        status,
        data.get("modelName", ""),
        data.get("modelID", ""),
        matches,
        len(ids),
        "ID matches only; mappings and rig movement require manual verification.",
    )


def recommendation_text(report, connected, available=(), advanced=False):
    if not connected:
        return "Offline", "Connect to VTube Studio to scan automatically."
    if report.status == "No model loaded":
        return "No model loaded", "Load a Live2D model in VTube Studio."
    if not report.matches:
        return "Checking / unavailable", "Automatic scan will retry; no compatibility verdict yet."
    found = [key for key, ids in report.matches if ids]
    if not found:
        return (
            "Standard mode recommended",
            "No known advanced IDs detected; custom rigs may still support advanced inputs.",
        )
    ready = sum(key in available for key in found) if advanced else 0
    headline = (
        "Advanced candidates detected"
        if len(found) == len(FEATURES)
        else "Partial advanced support detected"
    )
    if not advanced:
        return (
            headline,
            f"{len(found)}/{len(FEATURES)} features found. Advanced mode is optional; enable it and check model bindings.",
        )
    return (
        headline,
        f"{ready}/{len(found)} detected features have active matching inputs. Verify model bindings; motion is not confirmed.",
    )
