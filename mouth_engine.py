"""Opt-in geometric mouth mapping from ARKit coefficients, not audio/phoneme recognition."""

MOUTH_RANGES = {
    name: (0.0, 1.0)
    for name in (
        "LLFMouthA",
        "LLFMouthI",
        "LLFMouthU",
        "LLFMouthE",
        "LLFMouthO",
        "LLFLipSeal",
        "LLFMouthRound",
        "LLFMouthSpread",
        "LLFJawForward",
    )
}
MOUTH_RANGES["LLFJawX"] = (-1.0, 1.0)


def clamp(x, lo=0.0, hi=1.0):
    return max(lo, min(hi, x))


def smoothstep(x):
    x = clamp(x)
    return x * x * (3 - 2 * x)


def derive_mouth(v, jaw, form, puff, settings):
    def s(k):
        return clamp(v.get(k, 0.0))

    def mean(*keys):
        return sum(map(s, keys)) / len(keys)

    close = s("MouthClose")
    pressure = mean("MouthPressLeft", "MouthPressRight")
    tongue = s("TongueOut")
    # MouthClose is evidence of a lip seal even with an open jaw; require
    # appreciable evidence beyond the legacy jaw correction. Pressure alone
    # can occur during speech, so don't treat it as a complete seal.
    seal = smoothstep((close - 0.20) / 0.60)
    seal = max(seal, smoothstep((pressure - 0.40) / 0.50) * smoothstep((close - 0.12) / 0.40))
    seal = max(seal, smoothstep((puff - 0.15) / 0.60) * smoothstep((0.32 - jaw) / 0.22))
    seal *= 1 - tongue
    aperture = clamp(jaw * (1 - settings.lip_seal_assist * seal))
    # Full high-confidence lip contact overrides even a large jaw gain.
    if seal >= 0.98 and settings.lip_seal_assist >= 0.95:
        aperture = 0.0
    rounding = max(s("MouthFunnel"), s("MouthPucker") * 0.85)
    stretching = mean("MouthStretchLeft", "MouthStretchRight")
    smile = mean("MouthSmileLeft", "MouthSmileRight")
    spread = max(stretching, smile * 0.75)
    # Gate by aperture and actual shape, not a closed-lip pout or tongue.
    activity = smoothstep((aperture - 0.035) / 0.20) * (1 - seal) * (1 - tongue)
    rounded = smoothstep((rounding - 0.12) / 0.65)
    wide = smoothstep((spread - 0.12) / 0.65) * (1 - rounded)
    neutral = max(0.0, 1 - rounded - wide)
    tall = smoothstep((aperture - 0.16) / 0.48)
    # Continuous, overlapping geometric shape weights, not a hard classifier.
    extras = dict(
        LLFMouthA=activity * neutral * tall,
        LLFMouthI=activity * wide * (1 - tall),
        LLFMouthU=activity * rounded * (1 - tall),
        LLFMouthE=activity * wide * tall,
        LLFMouthO=activity * rounded * tall,
        LLFLipSeal=seal,
        LLFMouthRound=rounding,
        LLFMouthSpread=spread,
        LLFJawForward=s("JawForward"),
        LLFJawX=clamp(s("JawRight") - s("JawLeft"), -1, 1),
    )
    # Standard rigs have just MouthOpen/MouthSmile. Blend round vowels toward
    # negative form and stretched vowels toward positive form, preserving
    # intentional frowns/smiles, and leave the existing closed-pout logic alone.
    round_weight = activity * rounded * settings.vowel_shape_assist * (1 - smile)
    wide_weight = activity * wide * settings.vowel_shape_assist
    # Don't turn an intentional frown into a smile just from lip stretching.
    wide_weight *= 1 - mean("MouthFrownLeft", "MouthFrownRight")
    form += round_weight * (-1 - form) + wide_weight * (1 - form)
    # Preserve the legacy tongue output scale; expose optional sensitivity only.
    return {
        "MouthOpen": clamp(aperture * settings.mouth_gain),
        "MouthSmile": clamp(form, -1, 1),
        "TongueOut": clamp(tongue * settings.tongue_gain),
    }, extras


ARTICULATION_RANGES = {
    name: (0.0, 1.0)
    for name in (
        "LLFSmileLeft",
        "LLFSmileRight",
        "LLFFrownLeft",
        "LLFFrownRight",
        "LLFLipPressLeft",
        "LLFLipPressRight",
        "LLFUpperLip",
        "LLFLowerLip",
        "LLFLipRollUpper",
        "LLFLipRollLower",
        "LLFLipShrugUpper",
        "LLFLipShrugLower",
        "LLFPucker",
        "LLFFunnel",
        "LLFTongue",
        "LLFCheekPuff",
        "LLFJawOpen",
    )
}


def derive_articulation(v, jaw, form, puff, settings):
    """Independent calibrated jaw and lip seal; geometric shapes, not phonemes."""

    def s(k):
        return clamp(v.get(k, 0.0))

    def mean(*keys):
        return sum(map(s, keys)) / len(keys)

    close, tongue = s("MouthClose"), s("TongueOut")
    press = mean("MouthPressLeft", "MouthPressRight")
    seal = max(
        smoothstep((close - 0.16) / 0.67),
        smoothstep((press - 0.35) / 0.55) * smoothstep((close - 0.12) / 0.45),
        smoothstep((s("CheekPuff") - 0.20) / 0.65) * smoothstep((0.27 - jaw) / 0.20),
    )
    seal *= 1 - smoothstep((tongue - 0.1) / 0.65)
    aperture = clamp(jaw * (1 - settings.lip_seal_assist * seal))
    if seal >= 0.98 and settings.lip_seal_assist >= 0.95:
        aperture = 0.0
    funnel, pucker = s("MouthFunnel"), s("MouthPucker")
    stretch = mean("MouthStretchLeft", "MouthStretchRight")
    smile, frown = mean("MouthSmileLeft", "MouthSmileRight"), mean("MouthFrownLeft", "MouthFrownRight")
    rounding, spread = max(funnel, pucker * 0.85), max(stretch, smile * 0.75)
    activity = smoothstep((aperture - 0.035) / 0.20) * (1 - seal) * (1 - tongue)
    rounded = smoothstep((rounding - 0.12) / 0.65)
    wide = smoothstep((spread - 0.12) / 0.65) * (1 - rounded)
    neutral, tall = max(0.0, 1 - rounded - wide), smoothstep((aperture - 0.16) / 0.48)
    weights = [
        activity * neutral * tall,
        activity * wide * (1 - tall),
        activity * rounded * (1 - tall),
        activity * wide * tall,
        activity * rounded * tall,
    ]
    weights = [
        clamp(w * getattr(settings, "vowel_" + k.lower() + "_gain")) for k, w in zip("AIUEO", weights)
    ]
    total = max(1.0, sum(weights))
    extras = {"LLFMouth" + k: w / total for k, w in zip("AIUEO", weights)}
    extras.update(
        LLFLipSeal=seal,
        LLFMouthRound=rounding,
        LLFMouthSpread=spread,
        LLFJawForward=s("JawForward"),
        LLFJawX=clamp(s("JawRight") - s("JawLeft"), -1, 1),
        LLFSmileLeft=s("MouthSmileLeft"),
        LLFSmileRight=s("MouthSmileRight"),
        LLFFrownLeft=s("MouthFrownLeft"),
        LLFFrownRight=s("MouthFrownRight"),
        LLFLipPressLeft=s("MouthPressLeft"),
        LLFLipPressRight=s("MouthPressRight"),
        LLFUpperLip=mean("MouthUpperUpLeft", "MouthUpperUpRight"),
        LLFLowerLip=mean("MouthLowerDownLeft", "MouthLowerDownRight"),
        LLFLipRollUpper=s("MouthRollUpper"),
        LLFLipRollLower=s("MouthRollLower"),
        LLFLipShrugUpper=s("MouthShrugUpper"),
        LLFLipShrugLower=s("MouthShrugLower"),
        LLFPucker=pucker,
        LLFFunnel=funnel,
        LLFTongue=clamp(tongue * settings.tongue_gain),
        LLFCheekPuff=puff,
        LLFJawOpen=jaw,
    )
    rw = activity * rounded * settings.vowel_shape_assist * (1 - smile)
    ww = activity * wide * settings.vowel_shape_assist * (1 - frown)
    form = form * (1 - rw - ww) - rw + ww
    lip = clamp(
        extras["LLFUpperLip"]
        + extras["LLFLowerLip"]
        - s("MouthRollUpper")
        - s("MouthRollLower")
        - press * 0.5,
        -1.3,
        1.3,
    ) * (1 - tongue)
    standard = dict(
        MouthOpen=clamp(aperture * settings.mouth_gain),
        MouthSmile=clamp(form, -1, 1),
        TongueOut=extras["LLFTongue"],
    )
    advanced = dict(
        JawOpen=jaw,
        MouthFunnel=funnel,
        MouthPucker=clamp(max(stretch, mean("MouthDimpleLeft", "MouthDimpleRight")) - pucker, -1, 1),
        MouthShrug=mean("MouthShrugUpper", "MouthShrugLower"),
        MouthPressLip=press,
        MouthPressLipOpen=lip,
        LipPressOpen=lip,
    )
    return standard, extras, advanced
