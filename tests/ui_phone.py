"""Exercise the whole dashboard and UDP/WebSocket path with local test endpoints."""

import socket
import tempfile
import time
import tkinter as tk
from ipaddress import IPv4Network
from pathlib import Path
from unittest.mock import patch

from app import App, Storage, VERSION
from hotkeys import GlobalHotkey
from tests.test_hotkeys import FakeBackend
from tests.test_bridge import MockVTS, packet
from phone import Phone, device_key

PC = "192.168.16.5"
FIRST = "192.168.16.20"
MOVED = "192.168.16.25"


class Loopback:
    """Transport is real localhost UDP. Only the test addresses are translated."""

    def __init__(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.source = FIRST

    def bind(self, addr):
        assert addr[0] == PC
        self.sock.bind(("127.0.0.1", addr[1]))

    def recvfrom(self, size):
        data, addr = self.sock.recvfrom(size)
        assert addr[0] == "127.0.0.1"
        return data, (self.source, addr[1])

    def __getattr__(self, name):
        return getattr(self.sock, name)


def check():
    errors = []
    with (
        tempfile.TemporaryDirectory() as tmp,
        MockVTS() as vts,
        socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender,
        patch("phone.networks", return_value={PC: IPv4Network("192.168.16.0/24")}),
        patch.object(Phone, "check_adapter"),
        patch("app.GlobalHotkey", side_effect=lambda: GlobalHotkey(FakeBackend)),
        patch("app.messagebox.showerror", side_effect=lambda *args, **kw: errors.append(args)),
        patch("app.messagebox.askyesno", side_effect=[True, False, True]) as approve,
        patch("bridge.socket", wraps=socket) as sockets,
    ):
        sockets.socket.side_effect = lambda *args, **kwargs: Loopback()
        for key in ("AF_INET", "SOCK_DGRAM", "SOL_SOCKET", "timeout"):
            setattr(sockets, key, getattr(socket, key))
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            sockets.SO_EXCLUSIVEADDRUSE = socket.SO_EXCLUSIVEADDRUSE
        else:
            del sockets.SO_EXCLUSIVEADDRUSE
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as temp:
            temp.bind(("127.0.0.1", 0))
            port = temp.getsockname()[1]
        root = tk.Tk()
        root.report_callback_exception = lambda typ, exc, tb: errors.append(str(exc))
        storage = Storage(Path(tmp))
        app = App(root, storage)
        app.udp_var.set(str(port))
        app.vts_var.set(str(vts.port))

        def wait(predicate, device=None, ip=FIRST):
            end = time.monotonic() + 8
            while not predicate():
                if not app.engine.stop_event.is_set() and app.engine.udp and device:
                    app.engine.udp.source = ip
                    sender.sendto(packet(device=device), ("127.0.0.1", port))
                root.after(35, root.quit)
                root.mainloop()
                assert not errors, errors
                assert time.monotonic() < end, (
                    device,
                    app.engine.snapshot().phone,
                    app.engine.snapshot().vts,
                )

        def start():
            app.start_button.invoke()
            wait(lambda: app.engine.snapshot().connected)
            assert app.address_choice.instate(["disabled"])

        def stop():
            app.stop_button.invoke()
            wait(lambda: not app.controls_running and not app.engine.running)

        try:
            wait(lambda: app.selected_address.get() == PC)
            start()
            wait(lambda: app.engine.snapshot().received > 0, "device-one")
            assert root.title() == f"Mimovira  ·  {VERSION}"
            with vts.lock:
                auth = [
                    r["data"]
                    for r in vts.requests
                    if r["messageType"] in ("AuthenticationTokenRequest", "AuthenticationRequest")
                ]
            assert len(auth) >= 2
            assert all(
                d["pluginName"] == "Mimovira" and d["pluginDeveloper"] == "Mimovira Project"
                for d in auth
            )
            assert approve.call_count == 1
            assert approve.call_args.args == (
                "Mimovira",
                "Remember this phone?\nIt will connect automatically next time.",
            )
            assert approve.call_args.kwargs["default"] == "no"
            wait(lambda: app.engine.snapshot().sent > 0, "device-one")
            stop()
            start()
            wait(lambda: app.engine.snapshot().received > 0, "device-one", MOVED)
            assert approve.call_count == 1 and Phone.load(storage).phone_ip == MOVED
            stop()
            start()
            wait(lambda: approve.call_count >= 2, "device-two")
            t = time.monotonic()
            wait(lambda: time.monotonic() - t > 0.7, "device-two")
            assert approve.call_count == 2 and app.engine.snapshot().received == 0
            stop()
            start()
            wait(lambda: app.engine.snapshot().received > 0, "device-two")
            assert approve.call_count == 3
            assert set(Phone.load(storage).trusted) == {
                device_key("device-one"),
                device_key("device-two"),
            }
            generation = app.engine.generation
            wait(
                lambda: (
                    app.engine.generation > generation
                    and app.engine.snapshot().connected
                    and app.engine.snapshot().received > 0
                ),
                "device-one",
                MOVED,
            )
            assert app.engine.latest[0].device == "device-one" and approve.call_count == 3
            stop()
            print(
                "PASS: approve, send, restart, move IP, reject once, remember two phones and switch back"
            )
        finally:
            app.engine.stop()
            app.hotkeys.close()
            for thread in app.engine.threads:
                thread.join(3)
            root.destroy()


if __name__ == "__main__":
    check()
