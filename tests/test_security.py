"""Security and lifecycle regressions with synthetic local data only."""

import errno
import json
import socket
import struct
import sys
import tempfile
import time
import unittest
from pathlib import Path, PureWindowsPath
from unittest.mock import Mock, patch

from bridge import Bridge, Settings, Storage
from credentials import Credentials
from headless import run
from livelink import PacketError, decode_packet
from local_vts import local_connection, verify_owner
from model_support import plan
from phone import Phone
from safe_files import export_json
from streaming import StreamingStore
from tests.test_bridge import MockVTS, packet, until
from vts_client import AuthDenied, VTSClient
from win_security import _connection_pid, peer_image


class SecurityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.st = Storage(self.root / "data")
        self.engine = Bridge(Settings(), self.st)

    def test_approval_is_local_only(self):
        with patch.object(Phone, "check_adapter"):
            phone = Phone("192.168.1.4", "192.168.1.10")
            phone.save(self.st)
        self.assertEqual(Phone.load(self.st), phone)
        path = self.root / "backup.json"
        StreamingStore(self.st).export(path, Settings())
        self.assertNotIn("192.168", path.read_text())
        self.assertNotIn("phone_ip", path.read_text())

    def test_reject_invalid_addresses(self):
        for address in (
            "",
            "0.0.0.0",
            "1.1.1.1",
            "host",
            "127.0.0.1",
            "::1",
            "224.0.0.1",
            "255.255.255.255",
            "192.168.1.10",
            None,
            3,
        ):
            with self.subTest(address=address), self.assertRaises(ValueError):
                Phone(address, "192.168.1.10")
        with self.assertRaises(ValueError):
            Phone("192.168.1.10", "0.0.0.0")

    def test_headless_requires_saved_phone(self):
        with self.assertRaises(ValueError):
            run(self.engine)
        self.assertIsNone(self.engine.udp)

    def test_receiver_uses_selected_interface(self):
        with patch("bridge.socket.socket") as create, patch("bridge.threading.Thread"):
            self.engine.start(Phone("192.168.0.2", "192.168.0.3"))
            create.return_value.bind.assert_called_once_with(("192.168.0.3", 11111))
            self.assertEqual(self.engine.allowed_ip, "192.168.0.2")
            self.engine.stop()

    def feed(self, events):
        def read(_):
            if not events:
                self.engine.stop_event.set()
                raise socket.timeout()
            event = events.pop(0)
            if isinstance(event, Exception):
                raise event
            if callable(event):
                return event()
            return event

        self.engine.allowed_ip = "192.168.0.2"
        self.engine._receive(Mock(recvfrom=read))

    def test_decode_budget_and_sender_filter(self):
        event = (packet(), ("192.168.0.2", 5000))
        with patch("bridge.time.monotonic", return_value=1.0):
            self.feed([(packet(), ("192.168.0.9", 5000))]*20 + [event]*95)
        self.assertEqual(self.engine.state.received, 60)
        self.assertEqual(self.engine.state.dropped_excess, 35)

    def test_no_switch_after_interruption(self):
        addr = ("192.168.0.2", 5000)

        def after_pause():
            self.engine.latest = self.engine.latest[0], time.monotonic() - 10
            return packet(subject="another"), addr

        self.feed(
            [
                (packet(subject="other"), ("192.168.0.9", 1234)),
                (packet(subject="first"), addr),
                after_pause,
                (packet(subject="first"), addr),
            ]
        )
        self.assertEqual(self.engine.state.received, 2)
        self.assertEqual(self.engine.selected_source[2], "first")
        self.assertNotIn("first", str(self.engine.logs))
        self.assertNotIn(addr[0], str(self.engine.logs))

    def test_size_errors_do_not_stop_receiver(self):
        self.feed(
            [
                OSError(errno.EMSGSIZE, "size"),
                OSError(10040, "size"),
                (packet(), ("192.168.0.2", 5000)),
            ]
        )
        self.assertEqual(self.engine.state.invalid, 2)
        self.assertEqual(self.engine.state.received, 1)
        self.assertIsNone(self.engine.terminal_error)

    def test_unrecoverable_socket_error_has_clear_status(self):
        self.feed([OSError(errno.EBADF, "closed")])
        self.assertTrue(self.engine.stop_event.is_set())
        self.assertIn("UDP receive failed", self.engine.terminal_error)

    def test_denied_releases_udp(self):
        with MockVTS(deny=True) as server:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            engine = Bridge(Settings(udp_port=port, vts_port=server.port), self.st)
            engine.start()
            try:
                until(lambda: not engine.running)
                self.assertIn("denied", engine.snapshot().vts)
                self.assertIsNone(engine.udp)
                self.assertEqual(server.injections, [])
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                    sock.bind(("127.0.0.1", port))
            finally:
                engine.stop()

    def test_ctrl_chars_and_log_size(self):
        for name in ("hello\nlog", "x\ry", "a\x00b", " "):
            with self.assertRaises(PacketError):
                decode_packet(packet(subject=name))
        self.engine.log("abc\n" + "x" * 2000)
        self.assertNotIn("\n", self.engine.logs[-1])
        self.assertLess(len(self.engine.logs[-1]), 530)

    def test_bad_settings_are_kept_for_recovery(self):
        path = self.st.directory / "settings.json"
        for bad in (
            [],
            42,
            {"invert_x": "false"},
            {"blink_gain": True},
            {"gaze_zero": None},
            {"blink_zero": [False, True]},
            {"mouth_gain": 10**400},
            {"head_zero": [0, 1, 100]},
        ):
            path.write_text(json.dumps(bad))
            with self.assertRaises(ValueError):
                self.st.load_settings()
        self.st.save_settings(Settings.desktop())
        self.assertEqual(json.loads(next(self.st.directory.glob("*.bak")).read_text()), bad)
        self.assertEqual(self.st.load_settings().udp_port, 11111)

    def test_block_export_inside_data(self):
        for dest in ("tokens.json", "settings.json", "sub/fps.json"):
            with self.assertRaises(ValueError):
                export_json(self.st.directory / dest, {"x": 1}, self.st.directory)

    def test_large_model_and_recursive_json(self):
        path = self.root / "demo.vtube.json"
        with path.open("wb") as stream:
            stream.truncate(8_000_001)
        with self.assertRaises(ValueError):
            plan(path)
        path.write_text("[" * 4000 + "]" * 4000)
        with self.assertRaises(ValueError):
            plan(path)

    def test_authorization_restricted_to_path_and_port(self):
        secret = "example-test-only"
        owner = "c:/vts/vtube studio.exe"
        self.st.save_token(8001, secret, owner)
        self.assertEqual(self.st.load_token(8001, owner), secret)
        self.assertIsNone(self.st.load_token(8001, "d:/vtube studio.exe"))
        self.assertIsNone(self.st.load_token(8002, owner))
        for file in self.st.directory.iterdir():
            self.assertNotIn(secret.encode(), file.read_bytes())
        self.assertFalse((self.st.directory / "tokens.json").exists())
        second = Storage(self.st.directory)
        self.assertEqual(
            second.load_token(8001, owner), secret if sys.platform == "win32" else None
        )

    def test_dpapi_failure_never_falls_back_to_plaintext(self):
        creds = Credentials(self.st.directory)
        creds.windows = True
        with patch("credentials.dpapi", side_effect=OSError):
            creds.put(8001, "mock-secret")
        self.assertEqual(creds.get(8001), "mock-secret")
        self.assertTrue(creds.warning)
        self.assertFalse(creds.path.exists())
        self.assertFalse(creds.legacy.exists())

    def test_legacy_migration_only_after_secure_write(self):
        creds = Credentials(self.st.directory)
        creds.windows = True
        creds.legacy.write_text('{"8001": "example"}')
        with patch("credentials.dpapi", side_effect=OSError):
            creds.load()
        self.assertTrue(creds.legacy.exists())
        with patch("credentials.dpapi", return_value=b"test-double"):
            creds.load()
        self.assertFalse(creds.legacy.exists())
        self.assertEqual(creds.path.read_bytes(), b"test-double")
        self.assertEqual(creds.get(8001), "example")
        self.assertIsNone(creds.get(8001, "c:/vtube studio.exe"))

    def test_owner_check_fails_closed(self):
        fake = Mock()
        fake.getsockname.return_value = ("127.0.0.1", 51000)
        fake.getpeername.return_value = ("127.0.0.1", 8001)
        with patch("local_vts.sys.platform", "win32"), patch("local_vts.peer_image") as image:
            image.return_value = PureWindowsPath("C:/Test/Unrelated.exe")
            with self.assertRaises(AuthDenied):
                verify_owner(fake)
            image.return_value = PureWindowsPath("D:/Demo/VTube Studio.exe")
            self.assertTrue(verify_owner(fake).endswith("vtube studio.exe"))
            image.side_effect = OSError()
            with self.assertRaises(AuthDenied):
                verify_owner(fake)

    def test_local_socket_is_pinned_before_websocket(self):
        with (
            patch("local_vts.socket.create_connection") as create,
            patch("local_vts.connect") as ws,
            patch("local_vts.verify_owner", return_value="approved"),
        ):
            sock = create.return_value.__enter__.return_value
            sock.getpeername.return_value = ("127.0.0.1", 8001)
            with local_connection(8001) as (_, owner):
                self.assertEqual(owner, "approved")
            self.assertIs(ws.call_args.kwargs["sock"], sock)
            self.assertIsNone(ws.call_args.kwargs["proxy"])
            with self.assertRaises(AuthDenied), local_connection(8001, expected_owner="other"):
                self.fail()
            self.assertEqual(ws.call_count, 1)

    def test_windows_server_row_uses_both_port_numbers(self):
        loop = socket.inet_aton("127.0.0.1")

        def row(port, pid):
            return struct.pack(
                "<I4sI4sII", 5, loop, socket.htons(8001), loop, socket.htons(port), pid
            )

        table = struct.pack("<I", 2) + row(52000, 27) + row(51000, 39)
        self.assertEqual(_connection_pid(table, 51000, 8001), 39)
        with self.assertRaises(OSError):
            _connection_pid(table, 53000, 8001)

    def test_revoked_request_stops_control_flow(self):
        ws = Mock()
        client = VTSClient(ws, self.engine.stop_event)
        ws.recv.return_value = json.dumps(
            dict(requestID="mimovira-1", messageType="APIError", data=dict(errorID=50))
        )
        with self.assertRaises(AuthDenied):
            client.request("CurrentModelRequest")
        self.assertEqual(ws.send.call_count, 1)

    def test_cancel_does_not_send_credentials(self):
        from vts_client import Cancelled

        ws = Mock()
        self.engine.stop_event.set()
        client = VTSClient(ws, self.engine.stop_event)
        with self.assertRaises(Cancelled):
            client.request("AuthenticationRequest")
        ws.send.assert_not_called()

    def test_capacity_wait_does_not_send_extra_frames(self):
        ws = Mock()
        client = VTSClient(ws, self.engine.stop_event)
        seen = Mock()
        client.send_live({}, seen)
        client.send_live({}, seen)
        ws.recv.return_value = json.dumps(
            dict(requestID="mimovira-1", messageType="InjectParameterDataResponse")
        )
        client.wait_for_slot()
        self.assertEqual(len(client.pending), 1)
        self.assertEqual(ws.send.call_count, 2)
        seen.assert_called_once()

    @unittest.skipUnless(sys.platform == "win32", "Windows IP Helper API")
    def test_native_owner_on_windows(self):
        with socket.socket() as server:
            server.bind(("127.0.0.1", 0))
            server.listen(1)
            with socket.create_connection(server.getsockname(), timeout=2) as client:
                with server.accept()[0]:
                    image = peer_image(client.getsockname()[1], server.getsockname()[1])
                    self.assertEqual(image.name.casefold(), Path(sys.executable).name.casefold())
