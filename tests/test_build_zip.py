"""Pure-Python tests for scripts/build_zip.py (no QGIS required)."""
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.build_zip import build_zip, read_version  # noqa: E402


class BuildZipTest(unittest.TestCase):
    def test_contents_exclusions_and_determinism(self):
        version = read_version(ROOT)
        with tempfile.TemporaryDirectory() as tmp1, tempfile.TemporaryDirectory() as tmp2:
            v1, u1 = build_zip(ROOT, Path(tmp1))
            v2, u2 = build_zip(ROOT, Path(tmp2))

            self.assertEqual(v1.name, f"qgis_code-{version}.zip")
            self.assertEqual(u1.name, "qgis_code.zip")

            b1 = v1.read_bytes()
            b2 = v2.read_bytes()
            self.assertEqual(b1, b2, "ZIP output must be deterministic across builds")
            self.assertEqual(b1, u1.read_bytes(), "qgis_code.zip must be identical to versioned zip")
            self.assertEqual(b2, u2.read_bytes())

            with zipfile.ZipFile(v1, "r") as zf:
                names = zf.namelist()
                self.assertEqual(names, sorted(names))
                for info in zf.infolist():
                    self.assertEqual(info.date_time, (1980, 1, 1, 0, 0, 0))
                    self.assertTrue(info.filename.startswith("qgis_code/"))

                required = {
                    "qgis_code/__init__.py",
                    "qgis_code/plugin.py",
                    "qgis_code/metadata.txt",
                    "qgis_code/LICENSE",
                    "qgis_code/README.md",
                    "qgis_code/README.ja.md",
                    "qgis_code/icons/icon.svg",
                    "qgis_code/core/remote.py",
                    "qgis_code/client/qgis_remote.py",
                    "qgis_code/skills/qgis-live/SKILL.md",
                }
                self.assertTrue(required.issubset(set(names)))

                for name in names:
                    self.assertNotIn("/tests/", name)
                    self.assertNotIn("/docs/", name)
                    self.assertNotIn("/dist/", name)
                    self.assertNotIn("/.git", name)
                    self.assertNotIn("__pycache__", name)
                    self.assertFalse(name.endswith(".pyc"))
                    self.assertFalse(name.endswith(".zip"))
                    self.assertFalse(name.endswith("pyproject.toml"))


if __name__ == "__main__":
    unittest.main()
