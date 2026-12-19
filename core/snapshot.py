"""Project snapshot, safe-save, and temporary-file cleanup helpers."""
import os
import tempfile
import time
from pathlib import Path

from qgis.core import QgsProcessingUtils

from .constants import TEMP_MAX_AGE_SEC, TEMP_PREFIXES
from .logging_util import log_warning


def cleanup_temp_files(max_age_sec=TEMP_MAX_AGE_SEC, temp_dir=None, project_dir=None, keep_snapshots=5):
    """Delete stale qgis_code_* temporary files older than ``max_age_sec``."""
    base = Path(temp_dir or QgsProcessingUtils.tempFolder())
    cutoff = time.time() - max_age_sec
    removed = 0
    if base.is_dir():
        for entry in base.iterdir():
            if not entry.is_file() or not entry.name.startswith(TEMP_PREFIXES):
                continue
            try:
                if entry.stat().st_mtime < cutoff:
                    entry.unlink()
                    removed += 1
            except OSError as exc:
                log_warning(f"Failed to remove stale temp file {entry}: {exc}")
    if project_dir is not None:
        proj = Path(project_dir)
        if proj.is_dir():
            snaps = []
            for entry in proj.iterdir():
                if entry.is_file() and entry.name.startswith("qgis_code_snap_") and entry.suffix == ".qgz":
                    try:
                        snaps.append((entry.stat().st_mtime, entry))
                    except OSError as exc:
                        log_warning(f"Failed to stat snapshot {entry}: {exc}")
            snaps.sort(key=lambda item: item[0], reverse=True)
            for idx, (mtime, entry) in enumerate(snaps):
                if idx >= keep_snapshots or mtime < cutoff:
                    try:
                        entry.unlink()
                        removed += 1
                    except OSError as exc:
                        log_warning(f"Failed to remove stale snapshot {entry}: {exc}")
    return removed


def take_snapshot(project, temp_files=None):
    """Save a temporary .qgz snapshot of the project (without altering fileName/dirty state)."""
    # Always the Processing temp folder: never write into the user's (possibly synced) project folder.
    fd, path = tempfile.mkstemp(prefix="qgis_code_snap_", suffix=".qgz", dir=QgsProcessingUtils.tempFolder())
    os.close(fd)
    orig_name = project.fileName()
    orig_dirty = project.isDirty()
    try:
        ok = project.write(path)
    finally:
        project.setFileName(orig_name)
        project.setDirty(orig_dirty)
    if not ok:
        try:
            os.remove(path)
        except OSError:
            pass  # best-effort cleanup of failed snapshot
        return None
    if temp_files is not None:
        temp_files.append(path)
    return path


def latest_snapshot(project):
    """Return the path to the most recent .qgz snapshot, or None."""
    dirs = [Path(QgsProcessingUtils.tempFolder())]
    project_file = project.fileName()
    if project_file:
        dirs.append(Path(project_file).parent)
    snaps = [p for d in dirs if d.is_dir() for p in d.glob("qgis_code_snap_*.qgz")]
    if not snaps:
        return None
    return str(max(snaps, key=lambda p: p.stat().st_mtime))


def restore_snapshot(project, iface, path=None):
    """Restore project state from a previously saved .qgz snapshot (latest if ``path`` is None)."""
    if path is None:
        path = latest_snapshot(project)
        if path is None:
            return False, "No snapshot available to restore."
    if not path or not os.path.isfile(path):
        return False, "Snapshot file no longer exists."
    orig_name = project.fileName()
    if not project.read(path):
        return False, "Failed to read snapshot .qgz."
    project.setFileName(orig_name)
    project.setDirty(True)
    if iface is not None and iface.mapCanvas() is not None:
        iface.mapCanvas().refresh()
    return True, "Project state restored from snapshot."


def save_project_safe(project, path=None):
    """Save the current project without opening a modal Save dialog."""
    target = str(path) if path else project.fileName()
    if not target:
        raise ValueError("Project has no file name; pass a path to save_project_safe(path).")
    if not project.write(target):
        raise RuntimeError(f"Failed to save project to '{target}'.")
    return target
