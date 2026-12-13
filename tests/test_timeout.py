"""Unit tests for the execution timeout (pure Python)."""
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from qgis_code.core.timeout import Deadline, ExecutionTimeout, TimedProcessing  # noqa: E402


class FakeFeedback:
    def __init__(self):
        self.cancelled = False

    def cancel(self):
        self.cancelled = True


class FakeProcessing:
    def __init__(self, delay=0.0):
        self.delay = delay
        self.kwargs = None

    def run(self, alg, params, **kwargs):
        self.kwargs = kwargs
        time.sleep(self.delay)
        if kwargs["feedback"].cancelled:
            raise RuntimeError("cancelled")
        return {"alg": alg}

    other = "passthrough"


class TestDeadline(unittest.TestCase):
    def test_infinite_loop_is_interrupted(self):
        start = time.monotonic()
        with self.assertRaises(ExecutionTimeout):
            with Deadline(0.3):
                exec(compile("while True:\n    pass","<gen>", "exec"), {})
        self.assertLess(time.monotonic() - start, 3)

    def test_fast_code_and_disabled(self):
        with Deadline(5):
            total = sum(range(100))
        self.assertEqual(total, 4950)
        with Deadline(0):
            time.sleep(0.05)

    def test_trace_restored(self):
        before = sys.gettrace()
        with Deadline(1):
            pass
        self.assertIs(sys.gettrace(), before)

    def test_timed_processing_cancels_feedback_and_reports_timeout(self):
        proc = FakeProcessing(delay=0.6)
        with self.assertRaises(ExecutionTimeout):
            with Deadline(0.2) as dl:
                TimedProcessing(proc, dl, FakeFeedback).run("native:buffer", {})
        self.assertTrue(proc.kwargs["feedback"].cancelled)

    def test_timed_processing_passthrough(self):
        proc = FakeProcessing()
        with Deadline(5) as dl:
            tp = TimedProcessing(proc, dl, FakeFeedback)
            self.assertEqual(tp.run("a", {}), {"alg": "a"})
            self.assertEqual(tp.other, "passthrough")


if __name__ == "__main__":
    unittest.main()
