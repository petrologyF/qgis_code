"""Tracks background (QgsTask) jobs started by generated code (pure Python, no QGIS import)."""
import time

from .constants import (
    TASK_FINISHED_TTL_SEC as _FINISHED_TTL_SEC,
    TASK_MAX_FINISHED as _MAX_FINISHED,
)


class TaskTracker:
    """Bookkeeping for async jobs; reports back once every started job has finished."""

    def __init__(self):
        self._pending = {}  # id -> (description, cancel callable)
        self._results = []  # (id, description, ok, text)
        self._finished = {}  # id -> (description, ok, text, monotonic_ts)
        self._counter = 0
        self.on_all_done = None

    @property
    def pending(self):
        return {tid: desc for tid, (desc, _) in self._pending.items()}

    def start(self, description, cancel=None):
        self._counter += 1
        tid = f"task{self._counter}"
        self._pending[tid] = (description, cancel)
        return tid

    def _prune_finished(self, now=None):
        now = time.monotonic() if now is None else now
        cutoff = now - _FINISHED_TTL_SEC
        stale = [tid for tid, (_, _, _, ts) in self._finished.items() if ts < cutoff]
        for tid in stale:
            del self._finished[tid]
        while len(self._finished) > _MAX_FINISHED:
            oldest = next(iter(self._finished))
            del self._finished[oldest]

    def finish(self, tid, ok, text=""):
        entry = self._pending.pop(tid, None)
        if entry is None:
            return
        now = time.monotonic()
        self._results.append((tid, entry[0], bool(ok), text))
        if len(self._results) > _MAX_FINISHED:
            del self._results[: len(self._results) - _MAX_FINISHED]
        self._finished[tid] = (entry[0], bool(ok), text, now)
        self._prune_finished(now)
        if not self._pending and self.on_all_done is not None:
            callback, self.on_all_done = self.on_all_done, None
            callback()

    def status(self, tid, consume=False):
        """Return {"id", "state", "text"} for a task id."""
        self._prune_finished()
        if tid in self._pending:
            return {"id": tid, "state": "pending", "text": ""}
        entry = self._finished.pop(tid, None) if consume else self._finished.get(tid)
        if entry is not None:
            _desc, ok, text, _ts = entry
            return {"id": tid, "state": "ok" if ok else "failed", "text": text}
        return {"id": tid, "state": "unknown", "text": ""}

    def cancel_all(self):
        self.on_all_done = None
        for tid, (_, cancel) in list(self._pending.items()):
            if cancel is not None:
                try:
                    cancel()
                except Exception:  # noqa: BLE001 - a failing cancel callback must not block canceling remaining tasks
                    pass
        self._pending.clear()
        self._results.clear()
        self._finished.clear()

    def take_report(self):
        """Return (all_ok, text) for finished jobs and clear them."""
        results, self._results = self._results, []
        lines = [f"[{tid}] {'done' if ok else 'FAILED'}: {desc}\n{text}".rstrip() for tid, desc, ok, text in results]
        return all(r[2] for r in results), "[Background tasks finished]\n" + "\n\n".join(lines)
