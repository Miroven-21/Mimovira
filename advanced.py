"""Optional facial tracking inputs derived from ARKit data."""

from identity import PLUGIN_NAME
from mouth_engine import ARTICULATION_RANGES, MOUTH_RANGES

RANGES = {
    k: (0.0, 1.0)
    for k in (
        "JawOpen",
        "MouthFunnel",
        "MouthShrug",
        "BrowInnerUp",
        "EyeSquintL",
        "EyeSquintR",
        "CheekPuff",
        "TongueOut",
        "MouthPressLip",
        "Eye_Squint_L",
        "Eye_Squint_R",
    )
}
RANGES.update(
    MouthPucker=(-1.0, 1.0), MouthPressLipOpen=(-1.3, 1.3), LipPressOpen=(-1.3, 1.3), MouthX=(-1.0, 1.0)
)

RANGES.update(MOUTH_RANGES)
RANGES.update(ARTICULATION_RANGES)


def derive(v, swap=False, jaw_range=(0, 1)):
    def s(k):
        return max(0.0, min(1.0, v.get(k, 0.0)))

    def mean(*keys):
        return sum(map(s, keys)) / len(keys)

    left, right = ("Right", "Left") if swap else ("Left", "Right")
    lip = (
        sum(
            s(k)
            for k in (
                "MouthUpperUpLeft",
                "MouthUpperUpRight",
                "MouthLowerDownLeft",
                "MouthLowerDownRight",
            )
        )
        / 2
        - s("MouthRollUpper")
        - s("MouthRollLower")
    ) * (1 - s("TongueOut"))
    out = dict(
        JawOpen=(s("JawOpen") - jaw_range[0]) / (jaw_range[1] - jaw_range[0]),
        MouthFunnel=s("MouthFunnel"),
        MouthPucker=mean("MouthStretchLeft", "MouthStretchRight", "MouthDimpleLeft", "MouthDimpleRight")
        - s("MouthPucker"),
        MouthShrug=mean("MouthShrugUpper", "MouthShrugLower", "MouthPressLeft", "MouthPressRight"),
        MouthPressLip=mean("MouthPressLeft", "MouthPressRight"),
        MouthPressLipOpen=lip,
        LipPressOpen=lip,
        BrowInnerUp=s("BrowInnerUp"),
        EyeSquintL=s("EyeSquint" + left),
        EyeSquintR=s("EyeSquint" + right),
        Eye_Squint_L=s("EyeSquint" + left),
        Eye_Squint_R=s("EyeSquint" + right),
        CheekPuff=s("CheekPuff"),
        TongueOut=s("TongueOut"),
        MouthX=s("MouthRight") - s("MouthLeft"),
    )
    return {k: max(RANGES[k][0], min(RANGES[k][1], x)) for k, x in out.items()}


def register(client, parameters, log, mouth_engine=False, articulation=False):
    defaults = {
        p["name"]: (float(p["min"]), float(p["max"])) for p in parameters.get("defaultParameters", [])
    }
    custom = {p["name"]: p for p in parameters.get("customParameters", [])}
    result = dict(defaults)
    for name, (lo, hi) in RANGES.items():
        if name in MOUTH_RANGES and not mouth_engine:
            continue
        if name in ARTICULATION_RANGES and not (mouth_engine and articulation):
            continue
        if name in defaults:
            continue
        if name in custom:
            p = custom[name]
            # Never delete or modify another plugin's parameters.
            if p.get("addedBy") == PLUGIN_NAME:
                result[name] = (float(p["min"]), float(p["max"]))
            else:
                log(f"{name}: already registered by another plugin; not driven")
            continue
        try:
            client.request(
                "ParameterCreationRequest",
                {
                    "parameterName": name,
                    "explanation": "Local ARKit tracking input",
                    "min": lo,
                    "max": hi,
                    "defaultValue": 0.0,
                },
            )
            result[name] = (lo, hi)
        except RuntimeError as exc:
            log(f"{name}: registration failed: {exc}")
    return result
