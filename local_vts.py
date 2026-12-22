"""Restrict both VTS sessions to the original loopback TCP connection."""

import socket
import sys
from contextlib import contextmanager

from websockets.sync.client import connect

from bootstrap import installed
from vts_client import AuthDenied
from win_security import peer_image


def verify_owner(sock):
    if sys.platform != "win32":
        return ""
    try:
        image = peer_image(sock.getsockname()[1], sock.getpeername()[1])
    except OSError as exc:
        raise AuthDenied(
            "Cannot verify VTS. Run both apps normally and check the API port."
        ) from exc
    if image.name.casefold() != "vtube studio.exe":
        raise AuthDenied("The API port belongs to another app. Check the VTube Studio port.")
    return str(image).casefold()


@contextmanager
def local_connection(port, *, monitor=False, expected_owner=None):
    if not installed():
        raise AuthDenied("Install the locked websockets version with the supplied launcher.")
    timeout = 1 if monitor else 2
    endpoint = ("127.0.0.1", port)
    # A preconnected socket also prevents websockets from following redirects.
    with socket.create_connection(endpoint, timeout=timeout) as sock:
        sock.settimeout(None)
        if sock.getpeername() != endpoint:
            raise AuthDenied("Unexpected VTS address.")
        owner = verify_owner(sock)
        if expected_owner is not None and owner != expected_owner:
            raise AuthDenied("VTS process path changed. Reconnect to verify.")
        with connect(
            f"ws://127.0.0.1:{port}",
            sock=sock,
            proxy=None,
            open_timeout=timeout,
            close_timeout=0.2 if monitor else 0.5,
            compression=None,
            max_size=2**20,
        ) as ws:
            yield ws, owner
