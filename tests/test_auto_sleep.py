import socket
import tempfile
import time
import unittest
from pathlib import Path

from bridge import Bridge, Settings, Storage
from tests.test_bridge import MockVTS, frame, packet, until


class SleepTests(unittest.TestCase):
    def test_grace_and_demo(self):
        with tempfile.TemporaryDirectory() as tmp:
            e = Bridge(Settings(tracking_lost="sleep"), Storage(Path(tmp)))
            e.latest = frame({}), 10.0
            self.assertTrue(e._mapped(10.85)[1])
            self.assertEqual(e._mapped(11.01), ({}, False))
            e.pose_changed_at = 10.0
            e.latest = frame({}), 12.0
            self.assertFalse(e._mapped(12.0)[1])
            e.update_settings(Settings(tracking_lost="sleep", demo=True))
            self.assertTrue(e._mapped(13.0)[1])

    def test_loss_sleep_wake(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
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
            mock.reject_empty = True
            e.start()
            try:
                until(lambda: e.snapshot().connected)
                e.sleep_clip = None  # exercise native VTS fallback after connection reset
                sender.sendto(packet({"JawOpen": 0.25}), address)
                until(lambda: e.snapshot().sent >= 2)
                until(lambda: mock.has_injection(lambda d: not d["faceFound"]))
                with mock.lock:
                    self.assertEqual(mock.injections[-1]["parameterValues"][0]["weight"], 0.0)
                    n = len(mock.injections)
                time.sleep(0.12)
                self.assertEqual(n, len(mock.injections))
                sender.sendto(packet({"JawOpen": 0.36}), address)
                until(lambda: len(mock.injections) > n and mock.injections[-1]["faceFound"])
                with e.lock:
                    e.pose_changed_at = time.monotonic() - 2.1
                sender.sendto(packet({"JawOpen": 0.36}), address)
                until(lambda: "Frozen" in e.snapshot().phone and not mock.injections[-1]["faceFound"])
                sender.sendto(packet({"JawOpen": 0.3601}), address)
                until(lambda: mock.injections[-1]["faceFound"])
                self.assertEqual(sum(not d["faceFound"] for d in mock.injections), 2)
            finally:
                e.stop()
                until(lambda: not e.running)
