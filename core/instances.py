"""Per-instance registry for running QGIS_code remote servers (pure Python, no QGIS import)."""
import json
import math
import os
import stat
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from .constants import PIPE_NAME

REGISTRY_DIR_NAME = "qgis_code_instances"


def registry_dir(directory=None):
    """Return the directory storing <pid>.json instance files."""
    if directory is not None:
        return Path(directory)
    return Path(tempfile.gettempdir()) / REGISTRY_DIR_NAME


def list_pipes(prefix=PIPE_NAME, environ=None):
    """Return sorted active qgis_code_remote* pipe or socket names."""
    if os.name == "nt":
        try:
            return sorted(name for name in os.listdir(r"\\.\pipe") if name.startswith(prefix))
        except OSError:
            return []
    env = os.environ if environ is None else environ
    tmp_dir = (env.get("TMPDIR") or "/tmp").rstrip("/") or "/"
    try:
        names = []
        for entry in os.scandir(tmp_dir):
            if entry.name.startswith(prefix):
                try:
                    mode = entry.stat(follow_symlinks=False).st_mode
                except OSError:
                    continue
                if stat.S_ISSOCK(mode):
                    names.append(entry.name)
        return sorted(names)
    except OSError:
        return []


def compute_code_stamp(plugin_dir=None):
    """Return the newest st_mtime (float) of *.py files under the plugin directory."""
    root = Path(__file__).resolve().parent.parent if plugin_dir is None else Path(plugin_dir)
    if not root.is_dir():
        return 0.0
    newest = 0.0
    skip_dirs = {"tests", "__pycache__"}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in skip_dirs and not d.startswith(".")]
        for name in filenames:
            if not name.endswith(".py"):
                continue
            try:
                mtime = os.stat(os.path.join(dirpath, name)).st_mtime
            except OSError:
                continue
            if mtime > newest:
                newest = float(mtime)
    return newest


def write_instance(pid, pipe, project_path="", project_title="", directory=None, started=None, code_stamp=None):
    """Atomically write <pid>.json for a running QGIS_code server. Return the file Path."""
    pid_int = int(pid)
    target_dir = registry_dir(directory)
    target_dir.mkdir(parents=True, exist_ok=True)
    target_file = target_dir / f"{pid_int}.json"
    record = {
        "pid": pid_int,
        "pipe": str(pipe),
        "project_path": str(project_path or ""),
        "project_title": str(project_title or ""),
        "started": str(started) if started is not None else datetime.now(timezone.utc).isoformat(),
    }
    if code_stamp is not None:
        record["code_stamp"] = float(code_stamp)
    payload = json.dumps(record, ensure_ascii=False) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=f".{pid_int}_", suffix=".tmp", dir=str(target_dir))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(payload)
        os.replace(tmp_name, target_file)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise
    return target_file


def remove_instance(pid, directory=None):
    """Remove <pid>.json if present."""
    target_file = registry_dir(directory) / f"{int(pid)}.json"
    try:
        target_file.unlink()
    except FileNotFoundError:
        pass


def read_instances(directory=None):
    """Read all valid instance records from the registry directory, skipping corrupt files."""
    target_dir = registry_dir(directory)
    if not target_dir.is_dir():
        return []
    records = []
    for path in sorted(target_dir.glob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        pid = data.get("pid")
        pipe = data.get("pipe")
        if isinstance(pid, bool) or not isinstance(pid, int) or not isinstance(pipe, str) or not pipe:
            continue
        entry = {
            "pid": pid,
            "pipe": pipe,
            "project_path": str(data.get("project_path") or ""),
            "project_title": str(data.get("project_title") or ""),
            "started": str(data.get("started") or ""),
        }
        raw_stamp = data.get("code_stamp")
        if not isinstance(raw_stamp, bool) and isinstance(raw_stamp, (int, float)) and math.isfinite(raw_stamp):
            entry["code_stamp"] = float(raw_stamp)
        records.append(entry)
    return records


def prune_stale_instances(live_pipes, directory=None):
    """Remove registry files whose pipe is not in live_pipes. Return removed count."""
    target_dir = registry_dir(directory)
    if not target_dir.is_dir():
        return 0
    live_set = set(live_pipes)
    removed = 0
    for record in read_instances(target_dir):
        if record["pipe"] not in live_set:
            remove_instance(record["pid"], directory=target_dir)
            removed += 1
    return removed
