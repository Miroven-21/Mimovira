"""Authenticated VTube Studio requests and bounded in-flight tracking updates.

https://github.com/DenchiSoft/VTubeStudio#authentication
https://github.com/DenchiSoft/VTubeStudio#feeding-in-data-for-default-or-custom-parameters
"""

from __future__ import annotations

import json
import threading
import time
from typing import TYPE_CHECKING

from credentials import valid_token
from identity import PLUGIN_DEVELOPER, PLUGIN_NAME

if TYPE_CHECKING:
    from bridge import Storage


class APIError(RuntimeError):
    def __init__(self, code: int, message: str):
        self.code = code if type(code) is int else -1
        # Do not echo arbitrary peer-provided strings to logs or a stream.
        safe = {
            1: "Plugin API disabled. Enable it and reconnect.",
            8: "Authentication required. Start again to approve.",
            9: "Permission required. Review VTS permissions.",
            50: "Plugin authorization denied. Reconnect manually.",
            51: "Another approval is pending. Finish it before reconnecting.",
        }.get(self.code, "Request failed.")
        super().__init__(f"VTS error {self.code}: {safe}")


class AuthDenied(Exception):
    pass


def check_error(response, request):
    if response.get("messageType") != "APIError":
        return
    detail = response.get("data")
    error = APIError(detail.get("errorID", -1) if isinstance(detail, dict) else -1, "")
    if error.code in (1, 8, 51) or (error.code == 9 and request != "HotkeyTriggerRequest"):
        raise AuthDenied(str(error))
    if error.code == 50 and request not in (
        "AuthenticationRequest",
        "AuthenticationTokenRequest",
        "InjectParameterDataRequest",
    ):
        raise AuthDenied(str(error))
    raise error


class Cancelled(Exception):
    pass


class VTSClient:
    def __init__(self, ws, stop: threading.Event):
        self.ws, self.stop = ws, stop
        self.counter = 0
        # At most two unacknowledged live poses, on the same authenticated socket.
        self.pending = {}
        self.max_pending = 2

    def _send_request(self, message_type, data):
        if self.stop.is_set():
            raise Cancelled()
        self.counter += 1
        request_id = f"mimovira-{self.counter}"
        self.ws.send(
            json.dumps(
                {
                    "apiName": "VTubeStudioPublicAPI",
                    "apiVersion": "1.0",
                    "requestID": request_id,
                    "messageType": message_type,
                    "data": data or {},
                },
                separators=(",", ":"),
            )
        )
        return request_id

    def send_live(self, data, on_ack):
        if len(self.pending) >= self.max_pending:
            return False
        started = time.monotonic()
        request_id = self._send_request("InjectParameterDataRequest", data)
        self.pending[request_id] = (started, on_ack)
        return True

    def poll_live(self, timeout=0.0):
        if self.stop.is_set():
            raise Cancelled()
        if not self.pending:
            return
        oldest = min(start for start, _ in self.pending.values())
        remaining = oldest + 3.0 - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("VTS live injection acknowledgement timed out")
        try:
            response = json.loads(self.ws.recv(timeout=min(max(0.0, timeout), remaining)))
        except TimeoutError:
            return
        entry = self.pending.pop(response.get("requestID"), None)
        if entry is None:
            return  # unrelated event
        check_error(response, "InjectParameterDataRequest")
        if response.get("messageType") != "InjectParameterDataResponse":
            raise RuntimeError("Unexpected VTS live response.")
        entry[1](entry[0], time.monotonic())

    def wait_for_slot(self, deadline=None):
        """Wait for both the next frame and a free slot without an extra timer wake."""
        if deadline is None:
            deadline = time.perf_counter()
        while not self.stop.is_set():
            if len(self.pending) >= self.max_pending:
                # The deadline cannot release a slot. Wake on ACK or cancellation.
                self.poll_live(0.05)
                continue
            remaining = deadline - time.perf_counter()
            if remaining <= 0:
                return
            if self.pending:
                self.poll_live(min(remaining, 0.05))
            else:
                self.stop.wait(remaining)
        raise Cancelled()

    def drain_live(self):
        while self.pending:
            self.poll_live(0.05)

    def request(self, message_type: str, data: dict | None = None, timeout: float = 3.0) -> dict:
        # Control requests remain synchronous; drain earlier poses before changing mode.
        self.drain_live()
        request_id = self._send_request(message_type, data)
        deadline = time.monotonic() + timeout
        while not self.stop.is_set():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("VTS response timed out; stop and retry if authorizing.")
            try:
                response = json.loads(self.ws.recv(timeout=min(0.2, remaining)))
            except TimeoutError:
                continue
            if response.get("requestID") != request_id:
                continue
            check_error(response, message_type)
            expected = message_type.removesuffix("Request") + "Response"
            if response.get("messageType") != expected:
                raise RuntimeError("Unexpected VTS message.")
            result = response.get("data", {})
            if not isinstance(result, dict):
                raise RuntimeError("Invalid VTS response body.")
            return result
        raise Cancelled()

    def authenticate(self, storage: Storage, port: int, status, owner="") -> None:
        identity = {"pluginName": PLUGIN_NAME, "pluginDeveloper": PLUGIN_DEVELOPER}
        token = storage.load_token(port, owner)
        if token:
            try:
                data = self.request(
                    "AuthenticationRequest", {**identity, "authenticationToken": token}
                )
                if data.get("authenticated") is True:
                    return
            except APIError as exc:
                if exc.code != 50:
                    raise
                storage.save_token(port, None)
                raise AuthDenied(
                    "VTS authorization revoked. Start again to request access."
                ) from exc
            storage.save_token(port, None)
        status("Click Allow in VTube Studio", False)
        try:
            data = self.request("AuthenticationTokenRequest", identity, timeout=120)
        except APIError as exc:
            if exc.code == 50:
                raise AuthDenied("VTS authorization denied; stop and reconnect.") from exc
            raise
        token = data.get("authenticationToken")
        if not valid_token(token):
            raise AuthDenied("VTS did not return an auth token; stop and reconnect.")
        data = self.request("AuthenticationRequest", {**identity, "authenticationToken": token})
        if data.get("authenticated") is not True:
            raise AuthDenied("VTS authorization failed; stop and reconnect.")
        storage.save_token(port, token, owner)
