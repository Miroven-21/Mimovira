"""Exercise real queue and scheduling code without wall-clock scheduling jitter."""

import json
import threading
import unittest
from collections import deque
from unittest.mock import patch

from diagnostics import pace_frame
from vts_client import VTSClient


class SimulatedReplies:
    def __init__(self, latency):
        self.latency = latency
        self.now = 1.0
        self.queue = deque()
        self.peak = 0

    def send(self, payload):
        self.queue.append((self.now + self.latency, json.loads(payload)["requestID"]))
        self.peak = max(self.peak, len(self.queue))

    def recv(self, timeout):
        due, key = self.queue[0]
        if self.now + timeout < due:
            self.now += timeout
            raise TimeoutError
        self.now = max(due, self.now)
        self.queue.popleft()
        return json.dumps({"requestID": key, "messageType": "InjectParameterDataResponse"})

    def read(self):
        return self.now


class TimingTests(unittest.TestCase):
    def measure(self, latency):
        clock = SimulatedReplies(latency)
        stop = threading.Event()
        client = VTSClient(clock, stop)
        replies = []
        deadline = clock.now
        with (
            patch("vts_client.time.monotonic", clock.read),
            patch("vts_client.time.perf_counter", clock.read),
            patch.object(stop, "wait", side_effect=lambda dt: setattr(clock, "now", clock.now + dt)),
        ):
            for _ in range(240):
                client.wait_for_slot(deadline)
                start = clock.now
                self.assertTrue(client.send_live({}, lambda _, at: replies.append(at)))
                deadline, _ = pace_frame(deadline, clock.now, 60, started=start)
            client.drain_live()
        self.assertLessEqual(clock.peak, 2)
        self.assertEqual(len(replies), 240)
        rate = (len(replies) - 1) / (replies[-1] - replies[0])
        self.assertLessEqual(rate, 60.01)
        return rate

    def test_normal_replies(self):
        self.assertGreater(self.measure(0.003), 59.9)

    def test_delayed_replies(self):
        self.assertGreaterEqual(self.measure(0.027), 50)

    def test_two_frame_capacity(self):
        self.assertGreaterEqual(self.measure(0.036), 46)
