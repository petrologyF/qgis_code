"""Unit tests for the prompt history/favorites library (pure Python)."""
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from qgis_code.core import prompts  # noqa: E402
from qgis_code.core.prompts import PromptLibrary  # noqa: E402


class TestPromptLibrary(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "sub" / "prompts.json"

    def tearDown(self):
        self.tmp.cleanup()

    def test_record_dedupes_and_orders(self):
        lib = PromptLibrary(self.path)
        for t in ("a", "b", "c", "a", "  "):
            lib.record(t)
        self.assertEqual(lib.recent(), ["a", "c", "b"])

    def test_favorites_persist_and_survive_pruning(self):
        lib = PromptLibrary(self.path)
        lib.record("keep me")
        lib.set_favorite("keep me")
        old = prompts.MAX_RECENT
        prompts.MAX_RECENT = 2
        try:
            for t in ("x", "y", "z"):
                lib.record(t)
        finally:
            prompts.MAX_RECENT = old
        reloaded = PromptLibrary(self.path)
        self.assertEqual(reloaded.favorites(), ["keep me"])
        self.assertEqual(reloaded.recent(), ["z", "y"])

    def test_unfavorite_and_remove(self):
        lib = PromptLibrary(self.path)
        lib.set_favorite("t")
        self.assertEqual(lib.favorites(), ["t"])
        lib.set_favorite("t", False)
        self.assertEqual(lib.recent(), ["t"])
        lib.remove("t")
        self.assertEqual(lib.items, [])

    def test_corrupt_file_is_ignored(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_text("not json", encoding="utf-8")
        self.assertEqual(PromptLibrary(self.path).items, [])


if __name__ == "__main__":
    unittest.main()
