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

    def run(self, alg, params, *args, **kwargs):
        self.kwargs = kwargs
        self.args = args
        time.sleep(self.delay)
        fb = args[1] if len(args) >= 2 else kwargs["feedback"]
        if fb.cancelled:
            raise RuntimeError("cancelled")
        return {"alg": alg}

    def runAndLoadResults(self, alg, params, *args, **kwargs):
        return self.run(alg, params, *args, **kwargs)

    other = "passthrough"


class TestDeadline(unittest.TestCase):
    def test_infinite_loop_is_interrupted(self):
        start = time.monotonic()
        with self.assertRaises(ExecutionTimeout):
            with Deadline(0.3):
                exec(compile("while True:\n    pass","<qgis_code>", "exec"), {})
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

    def test_execution_timeout_not_caught_by_except_exception_and_finally_runs(self):
        ran_finally = []
        with self.assertRaises(ExecutionTimeout):
            with Deadline(0.15):
                try:
                    exec(compile("while True:\n    pass\n", "<qgis_code>", "exec"), {})
                except Exception:
                    self.fail("ExecutionTimeout must not be caught by except Exception")
                finally:
                    ran_finally.append(True)
                    ran_finally.append(True)
        self.assertEqual(len(ran_finally), 2)

    def test_callback_not_called_after_exit(self):
        fb = FakeFeedback()
        with Deadline(0.5) as dl:
            dl.on_expire(fb.cancel)
        time.sleep(0.05)
        self.assertFalse(fb.cancelled)

    def test_timed_processing_handles_none_feedback_positional_and_run_and_load(self):
        proc = FakeProcessing()
        with Deadline(5) as dl:
            tp = TimedProcessing(proc, dl, FakeFeedback)
            tp.run("a", {}, feedback=None)
            self.assertIsInstance(proc.kwargs["feedback"], FakeFeedback)
            tp.run("a", {}, "ctx", None)
            self.assertIsInstance(proc.args[1], FakeFeedback)
            self.assertEqual(tp.runAndLoadResults("b", {}), {"alg": "b"})

    def test_nested_exec_in_executed_code_is_interrupted(self):
        code = "exec('while True:\\n    pass')"
        with self.assertRaises(ExecutionTimeout):
            with Deadline(0.3):
                exec(compile(code, "<qgis_code>", "exec"), {})

    def test_frozen_and_foreign_generated_frames_are_not_interrupted(self):
        busy = "import time\nend = time.monotonic() + 0.4\nwhile time.monotonic() < end:\n    pass\n"
        for filename in ("<frozen importlib._bootstrap>", "<string>"):
            with self.subTest(filename=filename):
                with Deadline(0.1) as dl:
                    exec(compile(busy, filename, "exec"), {})
                self.assertTrue(dl.expired)


if __name__ == "__main__":
    unittest.main()
