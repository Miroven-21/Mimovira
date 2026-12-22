import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bridge import Settings, Storage


class PortableStorageTests(unittest.TestCase):
    def test_frozen_data_is_beside_executable_not_extraction_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            exe = root / "Release" / "Mimovira.exe"
            with (
                patch("bridge.sys.frozen", True, create=True),
                patch("bridge.sys.executable", str(exe)),
                patch("bridge.__file__", str(root / "temp" / "bridge.py")),
            ):
                storage = Storage()
                # Windows may spell the same temp directory with an 8.3 short name.
                expected = exe.parent / "data"
                self.assertTrue(
                    storage.directory.samefile(expected),
                    f"Expected settings in {expected}, got {storage.directory}",
                )
                storage.save_settings(Settings(head_gain=1.6))
                self.assertEqual(Storage().load_settings().head_gain, 1.6)

    def test_explicit_settings_directory_overrides_frozen_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with (
                patch("bridge.sys.frozen", True, create=True),
                patch("bridge.sys.executable", str(root / "app.exe")),
            ):
                storage = Storage(root / "isolated")
                self.assertEqual(storage.directory, root / "isolated")
                self.assertFalse((root / "data").exists())
