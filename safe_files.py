"""Bounded local JSON reads and same-directory atomic writes."""

import json
import os
import tempfile
from pathlib import Path


def bounded_bytes(path, limit=8_000_000):
    path = Path(path)
    if not path.is_file():
        raise ValueError("Expected a regular file.")
    if path.stat().st_size > limit:
        raise ValueError("File too large.")
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError("File too large.")
    return data


def parse_json(raw):
    try:
        text = raw.decode("utf-8-sig")
        result = json.loads(text)
        # Reject lone surrogate escapes before passing strings to Tk or saving files.
        if "\\u" in text:
            json.dumps(result, ensure_ascii=False).encode("utf-8")
        return result
    except (RecursionError, OverflowError) as exc:
        raise ValueError("JSON is too complex.") from exc


def read_json(path, limit=5_000_000):
    return parse_json(bounded_bytes(path, limit))


def atomic_write(path, data):
    path = Path(path)
    out = tempfile.NamedTemporaryFile(dir=path.parent, prefix=".mimovira-", delete=False)
    temp = Path(out.name)
    try:
        # The output is replaced atomically, including on Windows.
        with out as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def write_json(path, data):
    atomic_write(path, json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2).encode())


def export_json(path, data, directory):
    path = Path(path)
    if path.is_symlink() or path.resolve().is_relative_to(Path(directory).resolve()):
        raise ValueError("Save outside the active data folder, using a regular file.")
    if path.suffix.lower() != ".json":
        raise ValueError("Choose a JSON file.")
    write_json(path, data)
