"""Local device approval, reconnects, rejection, and synthetic network boundaries."""

import socket
import struct
import tempfile
import unittest
from ipaddress import IPv4Network
from pathlib import Path
from unittest.mock import Mock, patch

from bridge import Bridge, Settings, Storage
from phone import Discovery, Phone, _windows_rows, local_addresses, device_key
from privacy import forget
from streaming import StreamingStore
from tests.test_bridge import packet

PC = "192.168.5.50"
A = "192.168.5.42"
B = "192.168.5.49"
DEV = "synthetic-device-one"
OTHER = "synthetic-device-two"


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name) / "data"
        self.storage = Storage(self.directory)
        self.addr_patch = patch("phone.networks", return_value={PC: IPv4Network("192.168.5.32/27")})
        self.addr_patch.start()
        self.addCleanup(self.addr_patch.stop)
        adapter = patch.object(Phone, "check_adapter")
        adapter.start()
        self.addCleanup(adapter.stop)

    def session(self, **kwargs):
        return Discovery(Storage(self.directory), PC, **kwargs)

    def propose(self, d, ip=A, device=DEV, now=1):
        for i in range(3):
            self.assertFalse(d.offer(ip, device, "actor", now + i * 0.02))
        self.assertIsNotNone(d.pending)
        return d.pending

    def remember(self):
        d = self.session()
        request = self.propose(d)
        self.assertIsNone(Phone.load(self.storage))
        self.assertFalse(d.resolve(request, True, 1.1))
        self.assertTrue(d.offer(A, DEV, "actor", 1.2))
        return d

    def test_adapters(self):
        raw = struct.pack("<I", 2) + b"".join(
            struct.pack(
                "<4sI4sIIHH",
                socket.inet_aton(ip),
                1,
                socket.inet_aton("255.255.255.224"),
                0,
                0,
                0,
                0,
            )
            for ip in (PC, "127.0.0.1")
        )
        rows = list(_windows_rows(raw))
        self.assertEqual(rows[0], (PC, "255.255.255.224"))
        with self.assertRaises(OSError):
            list(_windows_rows(raw[:-1]))
        self.addr_patch.stop()
        with patch(
            "phone._interfaces",
            return_value=rows + [("1.1.1.1", "255.255.255.0"), ("10.0.0.5", "255.255.255.255")],
        ):
            self.assertEqual(local_addresses(), [PC])

    def test_same_subnet_only(self):
        d = self.session()
        for ip in (
            PC,
            "192.168.5.32",
            "192.168.5.63",
            "192.168.5.65",
            "10.0.0.2",
            "127.0.0.1",
            "8.8.8.8",
        ):
            self.assertFalse(d.on_link(ip))
        self.assertTrue(d.on_link(A))
        with self.assertRaises(ValueError):
            Discovery(self.storage, "192.168.5.53")

    def test_approval_survives_relaunch_and_dhcp(self):
        d = self.remember()
        self.assertFalse(d.offer(B, DEV, "actor", 1.4))
        self.assertTrue(d.offer(B, DEV, "actor", 3))
        self.assertIsNone(d.pending)
        self.assertEqual(Phone.load(self.storage).phone_ip, B)
        fresh = self.session()
        self.assertTrue(fresh.offer(A, DEV, "new subject", 100))
        self.assertIsNone(fresh.pending)
        self.assertEqual(fresh.trusted, (device_key(DEV),))
        self.assertFalse(fresh.offer(A, DEV, "different subject", 110))

    def test_only_once_even_with_multiple_phones(self):
        d = self.remember()
        for t in (1.21, 1.25, 1.35):
            self.assertFalse(d.offer(B, OTHER, "actor", t))
        self.assertIsNone(d.pending)
        new = self.propose(d, B, OTHER, 4)
        self.assertTrue(d.resolve(new, True, 4.1))
        self.assertEqual(len(Phone.load(self.storage).trusted), 2)
        for dev in (DEV, OTHER, DEV):
            session = self.session()
            self.assertTrue(session.offer(B, dev, "subject", 1))
            self.assertIsNone(session.pending)

    def test_wrong_id_at_known_ip_and_decline(self):
        self.remember()
        d = self.session()
        new = self.propose(d, A, OTHER)
        d.resolve(new, False, 1.1)
        for i in range(100):
            self.assertFalse(d.offer(B, OTHER, "actor", i + 2))
            self.assertIsNone(d.pending)
        self.assertTrue(d.offer(B, DEV, "actor", 103))
        self.assertEqual(Phone.load(self.storage).trusted, (device_key(DEV),))

    def test_stale_and_replaced_dialog(self):
        d = self.session()
        previous = self.propose(d)
        new = self.propose(d, B, OTHER, 4)
        self.assertFalse(d.resolve(previous, True, 4.2))
        self.assertIs(d.pending, new)
        self.assertFalse(d.resolve(new, True, 8))
        self.assertIsNone(Phone.load(self.storage))

    def test_saved_ip_only_never_approves_unknown_id(self):
        self.storage._write("phone.json", dict(phone_ip=A, pc_ip=PC))
        d = self.session()
        self.propose(d)
        self.assertEqual(d.trusted, ())

    def test_privacy_and_forget(self):
        self.remember()
        path = self.directory / "phone.json"
        self.assertNotIn(DEV, path.read_text())
        backup = self.directory.parent / "copy.json"
        StreamingStore(self.storage).export(backup, Settings())
        self.assertNotIn(device_key(DEV), backup.read_text())
        forget(self.storage, "phone")
        self.assertFalse(path.exists())
        self.propose(self.session())

    def test_failed_save_does_not_grant_access(self):
        d = self.session()
        pending = self.propose(d)
        with patch.object(d.storage, "_write", side_effect=OSError), self.assertRaises(OSError):
            d.resolve(pending, True, 1.2)
        self.assertFalse(d.trusted)
        self.assertIsNone(Phone.load(self.storage))

    def test_headless_never_trusts_new_phones(self):
        self.remember()
        d = self.session(interactive=False)
        for i in range(5):
            self.assertFalse(d.offer(A, OTHER, "actor", i))
        self.assertIsNone(d.pending)
        self.assertTrue(d.offer(B, DEV, "actor", 6))

    def test_receive_does_not_release_unapproved_frames(self):
        engine = Bridge(Settings(), self.storage)
        session = engine.discovery = self.session()

        def approve():
            self.assertIsNone(engine.latest)
            self.assertEqual(engine.state.received, 0)
            self.assertEqual(len(engine.calibration_frames), 0)
            self.assertIsNotNone(session.pending)
            session.resolve(session.pending, True, session.pending_seen)

        packets = [(packet(device=DEV), ("192.168.5.150", 11111))] * 4
        packets += [(b"invalid", (A, 11111))] + [(packet(device=DEV), (A, 11111))] * 3
        packets += [approve, (packet(device=DEV), (A, 11111)), (packet(device=OTHER), (A, 11111))]

        def receive(size):
            if not packets:
                engine.stop_event.set()
                raise socket.timeout()
            event = packets.pop(0)
            if callable(event):
                event()
                return packets.pop(0)
            return event

        engine._receive(Mock(recvfrom=receive))
        self.assertEqual(engine.state.invalid, 1)
        self.assertEqual(engine.state.received, 1)
        self.assertEqual(engine.latest[0].device, DEV)
        self.assertNotIn(DEV, str(engine.logs))
        self.assertNotIn(A, str(engine.logs))

    def test_invalid_database_fails_closed(self):
        for keys in (["invalid"], None, "bad", ["a" * 64] * 2):
            with self.subTest(keys=keys):
                self.storage._write("phone.json", dict(phone_ip=A, pc_ip=PC, trusted=keys))
                with self.assertRaises(ValueError):
                    self.session()
