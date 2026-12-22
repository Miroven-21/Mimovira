"""Bounded injection pipeline, using actual localhost WebSocket traffic."""

import json
import queue
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import Mock

from websockets.exceptions import ConnectionClosed

from bridge import APIError, Bridge, Settings, Storage, VTSClient
from tests.test_bridge import MockVTS, until


class DelayedAckVTS(MockVTS):
    """Delay live ACKs without blocking receipt of newer requests."""

    def __init__(self, delay=0.027):
        super().__init__()
        self.delay = delay
        self.outstanding = self.peak = 0

    def exchange(self, ws):
        owner = self
        # A single ordered sender keeps thread creation out of the latency
        # measurement. The reader continues accepting frames during the delay.
        replies = queue.Queue()
        stop = threading.Event()

        def send_replies():
            while (pending := replies.get()) is not None:
                deadline, raw = pending
                if stop.wait(max(0, deadline - time.monotonic())):
                    return
                with owner.lock:
                    owner.outstanding -= 1
                try:
                    ws.send(raw)
                except ConnectionClosed:
                    return

        class Wrapped:
            def __iter__(self):
                return iter(ws)

            def send(self, raw):
                if json.loads(raw).get("messageType") != "InjectParameterDataResponse":
                    return ws.send(raw)
                with owner.lock:
                    owner.outstanding += 1
                    owner.peak = max(owner.peak, owner.outstanding)
                replies.put((time.monotonic() + owner.delay, raw))

        sender = threading.Thread(target=send_replies, daemon=True)
        sender.start()
        try:
            super().exchange(Wrapped())
        finally:
            stop.set()
            replies.put(None)
            sender.join(timeout=1)


class PipelineTests(unittest.TestCase):
    def test_delayed_ack_keeps_cadence(self):
        with tempfile.TemporaryDirectory() as tmp, DelayedAckVTS() as mock:
            e = Bridge(Settings(demo=True, fps=60, vts_port=mock.port), Storage(Path(tmp)))
            e.start()
            try:
                until(lambda: e.snapshot().sent >= 15)
                until(lambda: e.snapshot().tx_fps >= 50, seconds=4)
                self.assertLessEqual(mock.peak, 2)
                self.assertGreaterEqual(mock.peak, 2)
                self.assertGreater(e.snapshot().health.ack_ms, 20)
            finally:
                e.stop()
                until(lambda: not e.running)

    def test_ack_just_past_two_frames(self):
        with tempfile.TemporaryDirectory() as tmp, DelayedAckVTS(0.036) as mock:
            engine = Bridge(Settings(demo=True, fps=60, vts_port=mock.port), Storage(Path(tmp)))
            engine.start()
            try:
                until(lambda: engine.snapshot().tx_fps >= 46, seconds=4)
                self.assertLessEqual(mock.peak, 2)
            finally:
                engine.stop()
                until(lambda: not engine.running)

    def test_no_unbounded_queue_or_fake_ack(self):
        ws = Mock()
        client = VTSClient(ws, threading.Event())
        ack = Mock()
        self.assertTrue(client.send_live({}, ack))
        self.assertTrue(client.send_live({}, ack))
        self.assertFalse(client.send_live({}, ack))
        self.assertEqual(ws.send.call_count, 2)
        ack.assert_not_called()
        ws.recv.return_value = json.dumps(
            {"requestID": "mimovira-2", "messageType": "InjectParameterDataResponse"}
        )
        client.poll_live()
        self.assertEqual(ack.call_count, 1)
        self.assertTrue(client.send_live({}, ack))
        self.assertEqual(len(client.pending), 2)
        ws.recv.return_value = json.dumps(
            {
                "requestID": "mimovira-1",
                "messageType": "APIError",
                "data": {"errorID": 50, "message": "revoked"},
            }
        )
        with self.assertRaises(APIError):
            client.poll_live()
        self.assertEqual(ack.call_count, 1)

    def test_missing_ack_times_out(self):
        ws = Mock()
        client = VTSClient(ws, threading.Event())
        ack = Mock()
        client.send_live({}, ack)
        client.pending["mimovira-1"] = (time.monotonic() - 3.1, ack)
        with self.assertRaises(TimeoutError):
            client.poll_live()
        ack.assert_not_called()
