"""Serialize writers and recover interrupted two-file imports before serving reads."""

import base64
import hashlib
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path

from safe_files import atomic_write, bounded_bytes, read_json, write_json

FILES = {"settings.json": 256_000, "streaming.json": 5_000_000}
JOURNAL = ".restore-pending.json"


@contextmanager
def exclusive(folder, name=".writer.lock"):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    if path.is_symlink():
        raise ValueError("Invalid data directory lock.")
    with path.open("a+b") as stream:
        try:
            if os.name == "nt":
                import msvcrt

                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise OSError("Data folder busy. Close the other Mimovira window or retry.") from exc
        try:
            yield
        finally:
            if os.name == "nt":
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream, fcntl.LOCK_UN)


def contents(path):
    if path.is_symlink():
        raise ValueError("A regular local settings file is required.")
    return bounded_bytes(path, FILES[path.name]) if path.exists() else None


def digest(raw):
    return hashlib.sha256(raw).digest() if raw is not None else None


def preserve(folder, prefix, raw):
    with tempfile.NamedTemporaryFile(dir=folder, prefix=prefix, suffix=".bak", delete=False) as f:
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())
    return Path(f.name)


def recover(folder):
    journal = folder / JOURNAL
    if not journal.exists():
        return
    if journal.is_symlink():
        raise ValueError("Invalid recovery file.")
    old = read_json(journal, 7_100_000)
    if not isinstance(old, dict) or set(old) != set(FILES):
        raise ValueError("Invalid restore journal. Preserve the data folder for recovery.")
    decoded = {}
    for name, value in old.items():
        if value is not None and not isinstance(value, str):
            raise ValueError("Invalid recovery data.")
        data = None if value is None else base64.b64decode(value, validate=True)
        if data is not None and len(data) > FILES[name]:
            raise ValueError("Invalid recovery size.")
        decoded[name] = data
    for name, data in decoded.items():
        path = folder / name
        if contents(path) == data:
            continue
        if data is None:
            path.unlink(missing_ok=True)
        else:
            atomic_write(path, data)
    journal.unlink()


@contextmanager
def transaction(folder):
    with exclusive(folder):
        recover(folder)
        yield


def replace_pair(storage, settings, profiles):
    # Caller holds the writer lock and has validated both new documents.
    folder = storage.directory
    old = {}
    for name in FILES:
        raw = contents(folder / name)
        old[name] = base64.b64encode(raw).decode("ascii") if raw is not None else None
    write_json(folder / JOURNAL, old)
    try:
        storage._write("settings.json", settings)
        storage._write("streaming.json", profiles)
        for name, data in zip(FILES, (settings, profiles)):
            if read_json(folder / name, FILES[name]) != data:
                raise OSError("Restore verification failed.")
        (folder / JOURNAL).unlink()
    except Exception:
        try:
            recover(folder)
        except (OSError, ValueError) as exc:
            raise OSError(
                "Restore interrupted. Keep the data folder intact and restart for recovery."
            ) from exc
        raise
