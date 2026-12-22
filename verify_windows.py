"""Local release verification. All writes use temporary settings."""

import subprocess
import sys
import tempfile
from pathlib import Path


def main():
    if sys.platform != "win32":
        raise SystemExit("Run this check on Windows.")
    root = Path(__file__).resolve().parent
    with tempfile.TemporaryDirectory() as temp:
        stages = [
            ("Unit and local integration tests", "-m", "unittest", "discover", "-v"),
            ("Start window", "app.py", "--smoke-test", "--settings-dir", temp),
            ("Headless entry point", "headless.py", "--help"),
            ("English navigation and recovery", "-m", "tests.ui_release"),
            ("Remembered devices and address changes", "-m", "tests.ui_phone"),
            ("Rendering and resize", "-m", "tests.ui_check"),
        ]
        for label, *args in stages:
            print(f"\n{label}", flush=True)
            result = subprocess.run(
                [sys.executable, "-E", "-s", "-B", *args], cwd=root, timeout=180
            )  # noqa: S603
            if result.returncode:
                raise SystemExit(f"Failed during {label}. Review the output above.")
    print("Local checks passed. Test live tracking with your phone and VTube Studio.")


if __name__ == "__main__":
    main()
