"""Decode the ARKit v6 packets sent by Live Link Face.

References:
https://github.com/Jules-NC/GodotARKit/blob/main/arkit_packet.gd
https://github.com/JimWest/PyLiveLinkFace/blob/main/pylivelinkface/pylivelinkface.py
"""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass

BLENDSHAPES = (
    "EyeBlinkLeft EyeLookDownLeft EyeLookInLeft EyeLookOutLeft EyeLookUpLeft "
    "EyeSquintLeft EyeWideLeft EyeBlinkRight EyeLookDownRight EyeLookInRight "
    "EyeLookOutRight EyeLookUpRight EyeSquintRight EyeWideRight JawForward "
    "JawLeft JawRight JawOpen MouthClose MouthFunnel MouthPucker MouthLeft "
    "MouthRight MouthSmileLeft MouthSmileRight MouthFrownLeft MouthFrownRight "
    "MouthDimpleLeft MouthDimpleRight MouthStretchLeft MouthStretchRight "
    "MouthRollLower MouthRollUpper MouthShrugLower MouthShrugUpper "
    "MouthPressLeft MouthPressRight MouthLowerDownLeft MouthLowerDownRight "
    "MouthUpperUpLeft MouthUpperUpRight BrowDownLeft BrowDownRight BrowInnerUp "
    "BrowOuterUpLeft BrowOuterUpRight CheekPuff CheekSquintLeft CheekSquintRight "
    "NoseSneerLeft NoseSneerRight TongueOut HeadYaw HeadPitch HeadRoll "
    "LeftEyeYaw LeftEyePitch LeftEyeRoll RightEyeYaw RightEyePitch RightEyeRoll"
).split()


class PacketError(ValueError):
    pass


@dataclass(frozen=True)
class FaceFrame:
    device: str
    subject: str
    values: dict[str, float]
    layout: str
    frame_number: int


def decode_packet(data: bytes) -> FaceFrame:
    """Read the v6 network layout; never search for floats heuristically.

    PyLiveLinkFace's LE uint32(6) + '$' + 36-byte UUID header is byte-for-byte
    identical to uint8(6) + BE uint32(36) + UUID. One parser handles both.
    """
    if not data or data[0] != 6:
        version = data[0] if data else "empty"
        raise PacketError(f"Unsupported data version {version}; select Live Link (ARKit) mode.")

    def string_at(offset: int) -> tuple[str, int]:
        if offset + 4 > len(data):
            raise PacketError("Missing string length")
        length = struct.unpack_from("!I", data, offset)[0]
        offset += 4
        if not 1 <= length <= 1024 or offset + length > len(data):
            raise PacketError("Invalid string length")
        name = data[offset : offset + length].decode("utf-8").rstrip("\x00")
        if not name.strip() or not name.isprintable():
            raise PacketError("Invalid ARKit source name")
        return name, offset + length

    def finish(device: str, subject: str, offset: int, layout: str) -> FaceFrame:
        if len(data) != offset + 17 + 61 * 4:
            raise PacketError(
                f"Data length mismatch: received {len(data)} bytes, expected {offset + 17 + 61 * 4}"
            )
        frame_number, subframe, fps, denominator, count = struct.unpack_from("!IfIIB", data, offset)
        if count != 61:
            raise PacketError(f"Channel count mismatch: received {count}, expected 61")
        if fps == 0 or denominator == 0 or not math.isfinite(subframe):
            raise PacketError("Invalid frame rate or subframe data")
        values = struct.unpack_from("!61f", data, offset + 17)
        if not all(math.isfinite(value) for value in values):
            raise PacketError("Expression data contains non-finite values")
        return FaceFrame(device, subject, dict(zip(BLENDSHAPES, values)), layout, frame_number)

    try:
        device, offset = string_at(1)
        subject, offset = string_at(offset)
        return finish(device, subject, offset, "ARKit v6")
    except (UnicodeDecodeError, struct.error) as exc:
        raise PacketError("Invalid ARKit frame header or name encoding") from exc


def demo_frame(now: float) -> FaceFrame:
    values = dict.fromkeys(BLENDSHAPES, 0.0)
    values.update(
        {
            "HeadYaw": 0.3 * math.sin(now),
            "HeadPitch": 0.15 * math.sin(now * 0.7),
            "HeadRoll": 0.15 * math.sin(now * 0.5),
            "JawOpen": 0.3 * (1 + math.sin(now * 3)),
            "MouthSmileLeft": 0.4,
            "MouthSmileRight": 0.4,
            "EyeBlinkLeft": 1.0 if now % 3 < 0.13 else 0.0,
            "EyeBlinkRight": 1.0 if now % 3 < 0.13 else 0.0,
            "BrowInnerUp": 0.3 * (1 + math.sin(now * 1.5)),
        }
    )
    return FaceFrame("demo", "Demo data (not phone)", values, "demo", int(now * 60))
