"""Wall-clock timeout for generated code running on the GUI thread (pure Python, no QGIS import)."""
import sys
import threading
import time

DEFAULT_TIMEOUT_SEC = 120


class ExecutionTimeout(Exception):
    """Raised inside generated code when it exceeds the time limit."""


class Deadline:
    """Context manager that aborts Python-level code after ``seconds`` (0 or None disables).

    Python bytecode is interrupted through ``sys.settrace``. Long native calls (such as one
    ``processing.run``) cannot be interrupted that way, so ``on_expire`` callbacks run from a
    timer thread; use them to cancel a ``QgsProcessingFeedback``.
    """

    def __init__(self, seconds):
        self.seconds = float(seconds or 0)
        self.expired = False
        self._callbacks = []
        self._timer = None
        self._end = 0.0
        self._prev_trace = None

    def on_expire(self, callback):
        self._callbacks.append(callback)

    def _fire(self):
        self.expired = True
        for cb in self._callbacks:
            try:
                cb()
            except Exception:  # noqa: BLE001 - a failing callback must not hide the timeout
                pass

    def _trace(self, frame, event, arg):
        if time.monotonic() > self._end:
            self.expired = True
            raise ExecutionTimeout(f"Execution timed out after {self.seconds:g} s.")
        return self._trace

    def __enter__(self):
        if self.seconds > 0:
            self._end = time.monotonic() + self.seconds
            self._prev_trace = sys.gettrace()
            sys.settrace(self._trace)
            self._timer = threading.Timer(self.seconds, self._fire)
            self._timer.daemon = True
            self._timer.start()
        return self

    def __exit__(self, exc_type, exc, tb):
        if self._timer is not None:
            self._timer.cancel()
            sys.settrace(self._prev_trace)
        if self.expired and exc_type is not None and not issubclass(exc_type, ExecutionTimeout):
            # A cancelled native call surfaces as another error; report the real cause.
            raise ExecutionTimeout(f"Execution timed out after {self.seconds:g} s.") from exc
        return False


class TimedProcessing:
    """Proxy for the ``processing`` module: ``run`` gets a feedback that a timeout cancels."""

    def __init__(self, processing, deadline, feedback_factory):
        self._processing = processing
        self._deadline = deadline
        self._feedback_factory = feedback_factory

    def run(self, algorithm, parameters, *args, **kwargs):
        if "feedback" not in kwargs and not args:
            feedback = self._feedback_factory()
            self._deadline.on_expire(feedback.cancel)
            kwargs["feedback"] = feedback
        return self._processing.run(algorithm, parameters, *args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._processing, name)
