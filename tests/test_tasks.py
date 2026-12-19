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

    def test_status_pending_ok_failed_unknown_and_consume(self):
        tr = TaskTracker()
        t1 = tr.start("clip")
        t2 = tr.start("buffer")
        self.assertEqual(tr.status(t1), {"id": t1, "state": "pending", "text": ""})
        self.assertEqual(tr.status("missing"), {"id": "missing", "state": "unknown", "text": ""})

        tr.finish(t1, True, "ok text")
        tr.finish(t2, False, "err text")
        self.assertEqual(tr.status(t1), {"id": t1, "state": "ok", "text": "ok text"})
        self.assertEqual(tr.status(t1, consume=True), {"id": t1, "state": "ok", "text": "ok text"})
        self.assertEqual(tr.status(t1), {"id": t1, "state": "unknown", "text": ""})
        self.assertEqual(tr.status(t2), {"id": t2, "state": "failed", "text": "err text"})

    def test_status_prunes_excess_and_expired_entries(self):
        from unittest.mock import patch

        tr = TaskTracker()
        with patch("qgis_code.core.tasks.time.monotonic", return_value=100.0):
            t_old = tr.start("old")
            tr.finish(t_old, True, "old")
        with patch("qgis_code.core.tasks.time.monotonic", return_value=3800.0):
            self.assertEqual(tr.status(t_old)["state"], "unknown")

        for i in range(105):
            tid = tr.start(f"job{i}")
            tr.finish(tid, True, f"out{i}")
        self.assertEqual(tr.status("task2")["state"], "unknown")
        self.assertEqual(tr.status("task106")["state"], "ok")

    def test_results_list_is_capped(self):
        tr = TaskTracker()
        for i in range(105):
            tid = tr.start(f"job{i}")
            tr.finish(tid, True, f"out{i}")
        self.assertEqual(len(tr._results), 100)
        ok, report = tr.take_report()
        self.assertTrue(ok)
        self.assertNotIn("job0", report)
        self.assertIn("job104", report)


if __name__ == "__main__":
    unittest.main()
