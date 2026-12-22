"""Protect VTS authorization per Windows user. Other systems keep it in memory."""

import json
import sys

from safe_files import atomic_write, bounded_bytes, parse_json, read_json
from win_security import dpapi


def valid_token(value):
    return (
        isinstance(value, str) and 0 < len(value) <= 64 and value.isascii() and value.isprintable()
    )


class Credentials:
    def __init__(self, directory):
        self.path = directory / "authorization.bin"
        self.legacy = directory / "tokens.json"
        self.memory = {}
        self.windows = sys.platform == "win32"
        self.warning = None

    def _persist(self):
        if self.windows:
            data = json.dumps(self.memory, allow_nan=False).encode()
            atomic_write(self.path, dpapi(data))

    def load(self):
        if not self.windows:
            return
        if self.path.exists():
            try:
                records = parse_json(dpapi(bounded_bytes(self.path, 131072), decrypt=True))
                if not isinstance(records, dict) or not all(
                    isinstance(v, dict)
                    and valid_token(v.get("token"))
                    and isinstance(v.get("owner"), str)
                    for v in records.values()
                ):
                    raise ValueError("Invalid records")
                self.memory = records
            except (OSError, ValueError):
                self.warning = "Could not open saved authorization. Approve the plugin again."
        if self.legacy.exists():
            try:
                if self.legacy.is_symlink():
                    raise ValueError("Invalid legacy file")
                old = read_json(self.legacy, 65536)
                if not isinstance(old, dict) or not all(
                    key.isascii()
                    and key.isdecimal()
                    and 1 <= int(key) <= 65535
                    and valid_token(value)
                    for key, value in old.items()
                ):
                    raise ValueError("Invalid old token format")
                for key, value in old.items():
                    self.memory.setdefault(key, dict(owner="", token=value))
                self._persist()
                self.legacy.unlink()
                self.warning = "Old approvals protected. Approve again to bind the current VTS installation."
            except (OSError, ValueError):
                self.warning = (
                    "Legacy tokens.json could not be migrated. Keep the old file private."
                )

    def get(self, port, owner=""):
        entry = self.memory.get(str(port))
        if entry and entry["owner"] == owner:
            return entry["token"]
        return None

    def put(self, port, token, owner=""):
        if token is None:
            self.memory.pop(str(port), None)
        elif valid_token(token):
            self.memory[str(port)] = dict(token=token, owner=owner)
        else:
            raise ValueError("Invalid VTS authorization.")
        try:
            self._persist()
        except OSError:
            self.warning = "Windows could not save authorization. This update is session only."
