"""Tracks background (QgsTask) jobs started by generated code (pure Python, no QGIS import)."""


class TaskTracker:
    """Bookkeeping for async jobs; reports back once every started job has finished."""

    def __init__(self):
        self._pending = {}  # id -> (description, cancel callable)
        self._results = []  # (id, description, ok, text)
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

    def finish(self, tid, ok, text=""):
        entry = self._pending.pop(tid, None)
        if entry is None:
            return
        self._results.append((tid, entry[0], bool(ok), text))
        if not self._pending and self.on_all_done is not None:
            callback, self.on_all_done = self.on_all_done, None
            callback()

    def cancel_all(self):
        self.on_all_done = None
        for tid, (_, cancel) in list(self._pending.items()):
            if cancel is not None:
                try:
                    cancel()
                except Exception:  # noqa: BLE001
                    pass
        self._pending.clear()
        self._results.clear()

    def take_report(self):
        """Return (all_ok, text) for finished jobs and clear them."""
        results, self._results = self._results, []
        lines = [f"[{tid}] {'done' if ok else 'FAILED'}: {desc}\n{text}".rstrip() for tid, desc, ok, text in results]
        return all(r[2] for r in results), "[Background tasks finished]\n" + "\n\n".join(lines)
