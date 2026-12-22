import socket
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from bridge import Bridge, Settings, Storage
from model_motion import REST
from sleep_motion import KEYS, Playback, SleepClip
from tests.test_bridge import MockVTS, packet, until


class ClipTests(unittest.TestCase):
    def test_curves_and_loop(self):
        channels = {k: [[0, 0], [0.3, 0], [0.7, 0], [1, 0]] for k in KEYS}
        channels["FaceAngleY"] = [[0, 0], [0.3, 10], [0.7, 10], [1, 0]]
        clip = SleepClip.from_data(dict(duration=1, channels=channels))
        self.assertAlmostEqual(clip.at(0.5)["FaceAngleY"], 7.5)
        self.assertEqual(clip.at(1), clip.at(0))

    def test_transitions(self):
        p = Playback(REST)
        live = {"EyeOpenLeft": 0.6}
        self.assertIs(p.apply(live, False, 0), live)
        self.assertEqual(p.apply({}, True, 1)["EyeOpenLeft"], 0.6)
        self.assertEqual(p.apply({}, True, 2)["EyeOpenLeft"], 0)
        self.assertEqual(p.apply(live, False, 3)["EyeOpenLeft"], 0)
        self.assertEqual(p.apply(live, False, 3.4), live)

    def test_sleep_injections_and_resume(self):
        with (
            TemporaryDirectory() as tmp,
            MockVTS() as mock,
            socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender,
        ):
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as temp:
                temp.bind(("127.0.0.1", 0))
                address = temp.getsockname()
            e = Bridge(
                Settings(tracking_lost="sleep", udp_port=address[1], vts_port=mock.port),
                Storage(Path(tmp)),
            )

            def current():
                with mock.lock:
                    if not mock.injections:
                        return {}
                    return {p["id"]: p["value"] for p in mock.injections[-1]["parameterValues"]}

            e.start()
            try:
                until(lambda: e.snapshot().connected)
                sender.sendto(packet({"JawOpen": 0.25}), address)
                until(lambda: current().get("EyeOpenLeft", 0) > 0.5)
                until(lambda: "Playing sleep motion" in e.snapshot().vts)
                until(lambda: current().get("EyeOpenLeft") == 0 and current().get("FaceAngleZ", 0) > 6)
                y = current()["FaceAngleY"]
                until(lambda: abs(current()["FaceAngleY"] - y) > 0.15)
                sender.sendto(packet({"JawOpen": 0.36}), address)
                until(lambda: current().get("EyeOpenLeft", 0) > 0.9 and "driving" in e.snapshot().vts)
            finally:
                e.stop()
                until(lambda: not e.running)
