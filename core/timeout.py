"""Wall-clock timeout for generated code running on the GUI thread (pure Python, no QGIS import)."""
import sys
import threading
import time

from .constants import DEFAULT_TIMEOUT_SEC

EXEC_FILENAME = "<qgis_code>"


class ExecutionTimeout(BaseException):
    """Raised inside generated code when it exceeds the time limit."""


def _is_executed_code(frame):
    """Return True for the executed script and for code it compiles itself (nested ``exec``)."""
    while frame is not None:
        name = frame.f_code.co_filename
        if name == EXEC_FILENAME:
            return True
        if not name.startswith("<") or name.startswith("<frozen "):
            return False
        frame = frame.f_back
    return False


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
        self._lock = threading.Lock()
        self._closed = False

    def on_expire(self, callback):
        with self._lock:
            if self._closed:
                return
            self._callbacks.append(callback)

    def _fire(self):
        with self._lock:
            if self._closed:
                return
            self.expired = True
            callbacks = list(self._callbacks)
        for cb in callbacks:
            try:
                cb()
            except Exception:  # noqa: BLE001 - a failing callback must not hide the timeout
                pass

    # Per-line tracing is limited to executed-code frames so the deadline never raises inside
    # unrelated frames. An exception raised in import machinery that runs under a Qt slot
    # ("<frozen importlib._bootstrap>") would leave a modal error dialog on screen.
    def _trace(self, frame, event, arg):
        if event == "call" and not _is_executed_code(frame):
            return None
        if time.monotonic() > self._end:
            self.expired = True
            sys.settrace(self._prev_trace)
            raise ExecutionTimeout(f"Execution timed out after {self.seconds:g} s.")
        return self._trace

    def __enter__(self):
        if self.seconds > 0:
            self._end = time.monotonic() + self.seconds
            self._prev_trace = sys.gettrace()
            self._timer = threading.Timer(self.seconds, self._fire)
            self._timer.daemon = True
            self._timer.start()
            sys.settrace(self._trace)
        return self

    def __exit__(self, exc_type, exc, tb):
        with self._lock:
            self._closed = True
        if self._timer is not None:
            self._timer.cancel()
        if self.seconds > 0:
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

    def _inject_feedback(self, args, kwargs):
        if len(args) >= 2:
            if args[1] is None:
                feedback = self._feedback_factory()
                self._deadline.on_expire(feedback.cancel)
                args = list(args)
                args[1] = feedback
            return tuple(args), kwargs
        if kwargs.get("feedback") is None:
            feedback = self._feedback_factory()
            self._deadline.on_expire(feedback.cancel)
            kwargs["feedback"] = feedback
        return args, kwargs

    def run(self, algorithm, parameters, *args, **kwargs):
        args, kwargs = self._inject_feedback(args, kwargs)
        return self._processing.run(algorithm, parameters, *args, **kwargs)

    def runAndLoadResults(self, algorithm, parameters, *args, **kwargs):
        args, kwargs = self._inject_feedback(args, kwargs)
        return self._processing.runAndLoadResults(algorithm, parameters, *args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._processing, name)
