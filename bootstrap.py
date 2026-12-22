"""Prepare a private venv with the hash-locked universal Python wheel."""

import importlib.metadata
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def required_version():
    pin, digest = (ROOT / "requirements.txt").read_text(encoding="ascii").split()
    if not re.fullmatch(r"websockets==[0-9]+(?:\.[0-9]+)+", pin) or not re.fullmatch(
        r"--hash=sha256:[0-9a-f]{64}", digest
    ):
        raise ValueError("Unexpected dependency lock.")
    return pin.split("==")[1]


def installed():
    try:
        return importlib.metadata.version("websockets") == required_version()
    except importlib.metadata.PackageNotFoundError:
        return False


def prepare():
    if sys.prefix == sys.base_prefix:
        raise SystemExit("Start with the supplied launcher or a virtual environment.")
    if sys.version_info[:2] not in ((3, 11), (3, 12)):
        raise SystemExit("Use Python 3.11 or 3.12 in a fresh folder.")
    try:
        import tkinter
    except ImportError as exc:
        raise SystemExit("Install Tcl/Tk with Python, then retry.") from exc
    print(
        f"Python {sys.version.split()[0]} / Tk {tkinter.TkVersion} / websockets {required_version()}",
        flush=True,
    )
    if installed():
        return
    wheels = ROOT / "wheels"
    source = (
        ["--no-index", "--find-links", str(wheels)]
        if wheels.is_dir()
        else ["--index-url", "https://pypi.org/simple"]
    )
    # sys.executable is the current venv interpreter. Arguments are fixed and shell-free.
    subprocess.run(  # noqa: S603
        [
            sys.executable,
            "-I",
            "-m",
            "pip",
            "--isolated",
            "install",
            "--disable-pip-version-check",
            "--only-binary=:all:",
            "--no-deps",
            "--require-hashes",
            *source,
            "-r",
            str(ROOT / "requirements.txt"),
        ],
        check=True,
    )
    if not installed():
        raise SystemExit("Dependency verification failed.")


if __name__ == "__main__":
    prepare()
