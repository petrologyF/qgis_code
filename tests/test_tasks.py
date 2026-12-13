"""Unit tests for the background task tracker (pure Python)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from qgis_code.core.tasks import TaskTracker  # noqa: E402


class TestTaskTracker(unittest.TestCase):
    def test_callback_fires_after_last_task(self):
        tr = TaskTracker()
        calls = []
        a, b = tr.start("buffer"), tr.start("dissolve")
        tr.on_all_done = lambda: calls.append(1)
        tr.finish(a, True, "ok")
        self.assertEqual(calls, [])
        self.assertEqual(list(tr.pending), [b])
        tr.finish(b, False, "boom")
        self.assertEqual(calls, [1])
        ok, text = tr.take_report()
        self.assertFalse(ok)
        self.assertIn("FAILED: dissolve", text)
        self.assertIn("done: buffer", text)
        self.assertEqual(tr.take_report()[1], "[Background tasks finished]\n")

    def test_cancel_all(self):
        tr = TaskTracker()
        cancelled = []
        tr.start("x", cancel=lambda: cancelled.append("x"))
        tr.on_all_done = lambda: cancelled.append("done")
        tr.cancel_all()
        self.assertEqual(cancelled, ["x"])
        self.assertEqual(tr.pending, {})

    def test_unknown_finish_ignored(self):
        TaskTracker().finish("nope", True)


if __name__ == "__main__":
    unittest.main()
