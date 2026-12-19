"""Run PyQGIS code in the open QGIS window (cross-platform, standard library only).

Usage:
    python qgis_remote.py script.py
    python qgis_remote.py < script.py
    python qgis_remote.py --preview        (save a small map image and print its path)
    python qgis_remote.py - --preview < script.py   (run the script, then the image)

Requires the QGIS_code plugin with "Allow external control" enabled.
Exit code: 0 success, 1 the script failed, 2 QGIS could not be reached, 3 timeout, 4 ambiguous (multiple windows).
"""
import argparse
import json
import math
import os
import shutil
import socket
import stat
import struct
import sys
import tempfile
import threading
import time
from pathlib import Path

EXIT_OK = 0
EXIT_SCRIPT_FAILED = 1
EXIT_UNREACHABLE = 2
EXIT_TIMEOUT = 3
EXIT_AMBIGUOUS = 4

PIPE_PREFIX = "qgis_code_remote"
REGISTRY_DIR_NAME = "qgis_code_instances"
MAX_REQUEST_BYTES = 1_000_000
DEFAULT_TIMEOUT_SEC = 130
STALE_CODE_TOLERANCE_SEC = 1.0
STALE_CODE_WARNING = (
    "WARNING: QGIS is running older QGIS_code code than the files on disk; "
    "restart QGIS to load the update."
)


def socket_path(name, environ=None):
    """Return the POSIX AF_UNIX socket path Qt's QLocalServer listens on."""
    env = os.environ if environ is None else environ
    tmpdir = (env.get("TMPDIR") or "/tmp").rstrip("/") or "/"
    return f"{tmpdir}/{name}" if tmpdir != "/" else f"/{name}"


def list_pipes():
    """Return active qgis_code_remote* pipe or socket names."""
    if os.name == "nt":
        try:
            return sorted(name for name in os.listdir(r"\\.\pipe") if name.startswith(PIPE_PREFIX))
        except OSError:
            return []
    tmp_dir = (os.environ.get("TMPDIR") or "/tmp").rstrip("/") or "/"
    try:
        names = []
        for entry in os.scandir(tmp_dir):
            if entry.name.startswith(PIPE_PREFIX):
                try:
                    mode = entry.stat(follow_symlinks=False).st_mode
                except OSError:
                    continue
                if stat.S_ISSOCK(mode):
                    names.append(entry.name)
        return sorted(names)
    except OSError:
        return []


def registry_dir(directory=None):
    """Return the directory storing <pid>.json instance files."""
    if directory is not None:
        return Path(directory)
    return Path(tempfile.gettempdir()) / REGISTRY_DIR_NAME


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


def compute_code_stamp(plugin_dir=None):
    """Return newest st_mtime (float) of *.py files in the plugin dir, or None if not a plugin dir."""
    root = Path(__file__).resolve().parent.parent if plugin_dir is None else Path(plugin_dir)
    if not ((root / "plugin.py").is_file() and (root / "metadata.txt").is_file()):
        return None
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


def is_instance_stale(entry, disk_stamp):
    """Return True if disk_stamp is more than 1.0 s newer than entry['code_stamp']."""
    if disk_stamp is None or entry is None:
        return False
    code_stamp = entry.get("code_stamp")
    if isinstance(code_stamp, bool) or not isinstance(code_stamp, (int, float)) or not math.isfinite(code_stamp):
        return False
    return float(disk_stamp) > float(code_stamp) + STALE_CODE_TOLERANCE_SEC


def build_live_entries(instances, live_pipes):
    """Combine live pipe names with registry metadata."""
    by_pipe = {inst["pipe"]: inst for inst in instances}
    entries = []
    for pipe in live_pipes:
        if pipe in by_pipe:
            entries.append(dict(by_pipe[pipe]))
            continue
        parsed_pid = None
        if pipe.startswith(PIPE_PREFIX + "_"):
            suffix = pipe[len(PIPE_PREFIX) + 1 :]
            if suffix.isdigit():
                parsed_pid = int(suffix)
        entries.append(
            {
                "pid": parsed_pid,
                "pipe": pipe,
                "project_path": "",
                "project_title": "",
                "started": "",
            }
        )
    return entries


def _matches_project(inst, text):
    inst_path = inst.get("project_path") or ""
    if inst_path and text:
        def norm(value):
            return os.path.normcase(os.path.normpath(value.replace("\\", "/")))

        if norm(inst_path) == norm(text):
            return True
    needle = text.lower()
    title = (inst.get("project_title") or "").lower()
    basename = os.path.basename(inst_path.replace("\\", "/")).lower()
    return needle in title or needle in basename


def _format_instance_table(entries, header):
    lines = [header, "PID\tTITLE\tPROJECT"]
    for inst in entries:
        pid_str = "" if inst.get("pid") is None else str(inst["pid"])
        title = inst.get("project_title") or ""
        path = inst.get("project_path") or ""
        lines.append(f"{pid_str}\t{title}\t{path}")
    lines.append("Select one with --pid PID, --project TEXT, or QGIS_REMOTE_PID / QGIS_REMOTE_PIPE.")
    return "\n".join(lines)


def select_pipe(args, environ, instances, live_pipes):
    """Select target pipe name. Return (pipe_name, error_code, message)."""
    explicit_pipe = getattr(args, "pipe", None)
    if explicit_pipe:
        return explicit_pipe, EXIT_OK, ""

    explicit_pid = getattr(args, "pid", None)
    if explicit_pid is not None:
        return f"{PIPE_PREFIX}_{explicit_pid}", EXIT_OK, ""

    env_pipe = environ.get("QGIS_REMOTE_PIPE")
    if env_pipe:
        return env_pipe, EXIT_OK, ""

    env_pid = environ.get("QGIS_REMOTE_PID")
    if env_pid:
        try:
            pid_val = int(env_pid)
        except ValueError:
            return None, EXIT_SCRIPT_FAILED, f"Invalid QGIS_REMOTE_PID: {env_pid!r}"
        return f"{PIPE_PREFIX}_{pid_val}", EXIT_OK, ""

    live_set = set(live_pipes)
    live_instances = [inst for inst in instances if inst.get("pipe") in live_set]

    project_query = getattr(args, "project", None)
    if project_query is not None:
        matches = [inst for inst in live_instances if _matches_project(inst, project_query)]
        if len(matches) == 1:
            return matches[0]["pipe"], EXIT_OK, ""
        if not matches:
            return None, EXIT_UNREACHABLE, f"No live QGIS window matches project {project_query!r}."
        return (
            None,
            EXIT_AMBIGUOUS,
            _format_instance_table(matches, f"Multiple QGIS windows match project {project_query!r}:"),
        )

    if len(live_instances) == 1:
        return live_instances[0]["pipe"], EXIT_OK, ""
    if len(live_instances) > 1:
        return (
            None,
            EXIT_AMBIGUOUS,
            _format_instance_table(live_instances, "Multiple QGIS windows are running:"),
        )
    return PIPE_PREFIX, EXIT_OK, ""


def _preprocess_argv(argv):
    """Join ``--preview-extent -12.5,...`` into ``--preview-extent=...`` so argparse accepts negative values."""
    out = []
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == "--preview-extent" and i + 1 < len(argv) and argv[i + 1].startswith("-") and not argv[i + 1].startswith("--"):
            out.append(f"--preview-extent={argv[i + 1]}")
            i += 2
            continue
        out.append(arg)
        i += 1
    return out


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Run PyQGIS code in the open QGIS window.",
        epilog="Exit codes: 0 success, 1 script failed, 2 unreachable, 3 timeout, 4 ambiguous (multiple windows).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("script", nargs="?", help="UTF-8 Python file; '-' or omitted reads stdin")
    parser.add_argument("--preview", action="store_true", help="save a map image and print its path")
    parser.add_argument("--preview-width", type=int, default=500, help="max width in px for --preview (default: 500)")
    parser.add_argument("--preview-out", help="copy the resulting preview PNG to PATH and print PATH")
    preview_target = parser.add_mutually_exclusive_group()
    preview_target.add_argument(
        "--preview-extent",
        metavar="XMIN,YMIN,XMAX,YMAX",
        help="render --preview at XMIN,YMIN,XMAX,YMAX (project CRS) without changing the canvas",
    )
    preview_target.add_argument(
        "--preview-layer",
        metavar="NAME",
        help="render --preview zoomed to layer NAME or ID without changing the canvas",
    )
    preview_target.add_argument(
        "--preview-layout",
        metavar="NAME",
        help="render print layout NAME and print its path",
    )
    parser.add_argument("--wait", metavar="TID", help="poll background task TID until it finishes")
    parser.add_argument("--wait-interval", type=float, default=1.0, help="polling interval in seconds for --wait")
    parser.add_argument("--json", action="store_true", help="print the raw reply JSON")
    parser.add_argument("--auto-restore", action="store_true", help="restore snapshot if the script fails")
    parser.add_argument("--list", action="store_true", help="list active QGIS_code instances/pipes and exit")
    parser.add_argument("--pid", type=int, help="target a specific QGIS process PID")
    parser.add_argument("--project", metavar="TEXT", help="target QGIS window whose project path or title matches TEXT")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_SEC, help="reply timeout in seconds")
    parser.add_argument(
        "--install-skill",
        nargs="?",
        const="~/.claude/skills",
        metavar="TARGET_DIR",
        help="install the bundled qgis-live skill into TARGET_DIR (default: ~/.claude/skills) and exit",
    )
    parser.add_argument("--force", action="store_true", help="overwrite existing files when using --install-skill")
    parser.add_argument("--pipe", default=None, help=argparse.SUPPRESS)
    raw_argv = sys.argv[1:] if argv is None else list(argv)
    return parser.parse_args(_preprocess_argv(raw_argv))


def read_code(script, preview):
    """Return the code to send. ``--preview`` alone reads nothing from stdin."""
    if script and script != "-":
        with open(script, encoding="utf-8-sig") as f:
            return f.read()
    if script == "-" or not preview:
        return sys.stdin.buffer.read().decode("utf-8-sig")
    return ""


def _write_all(pipe, payload):
    view = memoryview(payload)
    while view:
        written = pipe.write(view)
        if not written:
            raise OSError("Failed to write request to QGIS pipe")
        view = view[written:]


def parse_preview_extent(raw):
    """Parse 'XMIN,YMIN,XMAX,YMAX' into [xmin, ymin, xmax, ymax] floats, or raise ValueError."""
    parts = [p.strip() for p in str(raw).split(",")]
    if len(parts) != 4 or any(not p for p in parts):
        raise ValueError(f"Invalid --preview-extent {raw!r}: expected XMIN,YMIN,XMAX,YMAX.")
    try:
        vals = [float(p) for p in parts]
    except ValueError as exc:
        raise ValueError(f"Invalid --preview-extent {raw!r}: coordinates must be numbers.") from exc
    if not all(math.isfinite(v) for v in vals):
        raise ValueError(f"Invalid --preview-extent {raw!r}: coordinates must be finite.")
    xmin, ymin, xmax, ymax = vals
    if xmin >= xmax or ymin >= ymax:
        raise ValueError(f"Invalid --preview-extent {raw!r}: require XMIN < XMAX and YMIN < YMAX.")
    return vals


def send(
    pipe_name,
    code,
    preview=False,
    preview_width=500,
    preview_extent=None,
    preview_layer=None,
    preview_layout=None,
    timeout=DEFAULT_TIMEOUT_SEC,
):
    """Send the code to QGIS and return its reply. Raise OSError/TimeoutError/ValueError on failure."""
    payload_dict = {"code": code, "preview": bool(preview), "preview_width": int(preview_width)}
    if preview_extent is not None:
        payload_dict["preview_extent"] = [float(v) for v in preview_extent]
    if preview_layer is not None:
        payload_dict["preview_layer"] = str(preview_layer)
    if preview_layout is not None:
        payload_dict["preview_layout"] = str(preview_layout)
    payload = (json.dumps(payload_dict) + "\n").encode("utf-8")
    if len(payload) > MAX_REQUEST_BYTES:
        raise ValueError("Request is too large.")
    result = {}

    def _worker():
        data = b""
        try:
            if os.name == "nt":
                with open(rf"\\.\pipe\{pipe_name}", "r+b", buffering=0) as pipe:
                    _write_all(pipe, payload)
                    while not data.endswith(b"\n"):
                        chunk = pipe.read(65536)
                        if not chunk:
                            break
                        data += chunk
            else:
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                    sock.connect(socket_path(pipe_name))
                    sock.sendall(payload)
                    while not data.endswith(b"\n"):
                        chunk = sock.recv(65536)
                        if not chunk:
                            break
                        data += chunk
        except OSError as exc:
            # QGIS closes the pipe/socket right after replying; that is fine if the reply is complete.
            if not data.endswith(b"\n"):
                result["error"] = exc
                return
        if not data.endswith(b"\n"):
            result["error"] = OSError("QGIS closed the connection without a full reply")
            return
        try:
            result["reply"] = json.loads(data.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            result["error"] = OSError(f"Invalid reply from QGIS: {exc}")

    thread = threading.Thread(target=_worker, daemon=True)
    thread.start()
    thread.join(timeout if timeout and timeout > 0 else None)
    if thread.is_alive():
        raise TimeoutError(f"Timed out waiting for QGIS reply after {timeout:g} s.")
    if "error" in result:
        raise result["error"]
    return result["reply"]


def _read_png_size(path):
    """Return (width, height) from a PNG IHDR header, or None on any read/format error."""
    try:
        with open(path, "rb") as f:
            header = f.read(24)
    except OSError:
        return None
    if len(header) < 24 or header[:8] != b"\x89PNG\r\n\x1a\n" or header[12:16] != b"IHDR":
        return None
    try:
        width, height = struct.unpack(">II", header[16:24])
    except struct.error:
        return None
    if width <= 0 or height <= 0:
        return None
    return width, height


def _annotate_preview_size(output):
    lines = output.splitlines()
    for idx in range(len(lines) - 1, -1, -1):
        candidate = lines[idx].strip()
        if candidate and os.path.isfile(candidate):
            size = _read_png_size(candidate)
            if size is not None:
                lines[idx] = f"{candidate} ({size[0]}x{size[1]})"
            return "\n".join(lines)
    return output


def _copy_preview_out(output, dest_path):
    lines = output.splitlines()
    for idx in range(len(lines) - 1, -1, -1):
        candidate = lines[idx].strip()
        if candidate and os.path.isfile(candidate):
            dest = Path(dest_path)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(candidate, dest)
            lines[idx] = str(dest)
            return "\n".join(lines)
    return output


def _wait_for_task(pipe_name, tid, interval, timeout, as_json=False):
    deadline = time.monotonic() + timeout if timeout and timeout > 0 else None
    code = f"import json\nprint(json.dumps(task_status({tid!r}, consume=True)))\n"
    while True:
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                print(f"Timed out waiting for task '{tid}'.", file=sys.stderr)
                return EXIT_TIMEOUT
            req_timeout = remaining
        else:
            req_timeout = timeout
        reply = send(pipe_name, code, timeout=req_timeout)
        if not reply["ok"]:
            if as_json:
                print(json.dumps(reply, ensure_ascii=False))
            else:
                print(reply["output"])
            return EXIT_SCRIPT_FAILED
        status = json.loads(reply["output"].strip().splitlines()[-1])
        state = status.get("state")
        if state != "pending":
            if as_json:
                print(json.dumps(status, ensure_ascii=False))
            else:
                text = status.get("text", "")
                if text:
                    print(text)
                elif state == "unknown":
                    print(f"Task '{tid}' is unknown.")
            return EXIT_OK if state == "ok" else EXIT_SCRIPT_FAILED
        sleep_for = max(0.05, float(interval))
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                print(f"Timed out waiting for task '{tid}'.", file=sys.stderr)
                return EXIT_TIMEOUT
            sleep_for = min(sleep_for, remaining)
        time.sleep(sleep_for)


def _find_bundled_skill():
    """Locate the bundled skills/qgis-live directory in repo or installed wheel."""
    here = Path(__file__).resolve().parent
    for candidate in (here / "skills" / "qgis-live", here.parent / "skills" / "qgis-live"):
        if candidate.is_dir() and (candidate / "SKILL.md").is_file():
            return candidate
    return None


def install_skill(target_dir="~/.claude/skills", force=False):
    """Copy the bundled qgis-live skill into <target_dir>/qgis-live. Return destination Path."""
    src = _find_bundled_skill()
    if src is None:
        raise FileNotFoundError("Bundled qgis-live skill directory was not found.")
    dest = Path(target_dir).expanduser() / "qgis-live"
    if dest.exists() and not force:
        raise FileExistsError(f"Skill directory already exists: {dest} (pass --force to overwrite)")
    shutil.copytree(src, dest, dirs_exist_ok=True)
    return dest


def _auto_restore(pipe_name, snapshot, timeout, to_stderr=False):
    reply = send(pipe_name, f"print(restore_snapshot({snapshot!r}))\n", timeout=timeout)
    stream = sys.stderr if to_stderr else sys.stdout
    print(f"[Auto-restored snapshot] {reply.get('output', '')}".strip(), file=stream)


def main():
    args = parse_args()
    if args.preview_extent is not None or args.preview_layer is not None or args.preview_layout is not None:
        args.preview = True
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")

    preview_extent = None
    if args.preview_extent is not None:
        try:
            preview_extent = parse_preview_extent(args.preview_extent)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return EXIT_SCRIPT_FAILED

    if args.list:
        entries = build_live_entries(read_instances(), list_pipes())
        disk_stamp = compute_code_stamp()
        warned = False
        for entry in entries:
            stale = is_instance_stale(entry, disk_stamp)
            entry["stale"] = stale
            if stale and not warned:
                print(STALE_CODE_WARNING, file=sys.stderr)
                warned = True
        if args.json:
            print(json.dumps(entries, ensure_ascii=False))
        else:
            for entry in entries:
                pid_str = "" if entry["pid"] is None else str(entry["pid"])
                print(f"{pid_str}\t{entry['project_title']}\t{entry['project_path']}\t{entry['pipe']}")
        return EXIT_OK

    if args.install_skill is not None:
        try:
            dest = install_skill(args.install_skill, force=args.force)
        except (FileExistsError, FileNotFoundError, OSError) as exc:
            print(str(exc), file=sys.stderr)
            return EXIT_SCRIPT_FAILED
        print(f"Installed qgis-live skill to {dest}")
        return EXIT_OK

    instances = read_instances()
    pipe_name, err_code, err_msg = select_pipe(args, os.environ, instances, list_pipes())
    if err_code != EXIT_OK:
        print(err_msg, file=sys.stderr)
        return err_code

    disk_stamp = compute_code_stamp()
    selected_entry = next((inst for inst in instances if inst.get("pipe") == pipe_name), None)
    if is_instance_stale(selected_entry, disk_stamp):
        print(STALE_CODE_WARNING, file=sys.stderr)

    if args.wait:
        try:
            return _wait_for_task(pipe_name, args.wait, args.wait_interval, args.timeout, as_json=args.json)
        except TimeoutError as exc:
            print(str(exc), file=sys.stderr)
            return EXIT_TIMEOUT
        except OSError as exc:
            print(
                f"Cannot reach QGIS ({exc}). Start QGIS and turn on "
                "Plugins > QGIS_code > Allow external control.",
                file=sys.stderr,
            )
            return EXIT_UNREACHABLE

    try:
        code = read_code(args.script, args.preview)
    except (UnicodeDecodeError, OSError) as exc:
        print(f"Cannot read script: {exc}", file=sys.stderr)
        return EXIT_SCRIPT_FAILED

    try:
        reply = send(
            pipe_name,
            code,
            preview=args.preview,
            preview_width=args.preview_width,
            preview_extent=preview_extent,
            preview_layer=args.preview_layer,
            preview_layout=args.preview_layout,
            timeout=args.timeout,
        )
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_SCRIPT_FAILED
    except TimeoutError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_TIMEOUT
    except OSError as exc:
        print(
            f"Cannot reach QGIS ({exc}). Start QGIS and turn on "
            "Plugins > QGIS_code > Allow external control.",
            file=sys.stderr,
        )
        return EXIT_UNREACHABLE

    output = reply["output"]
    if args.preview_out and reply["ok"]:
        output = _copy_preview_out(output, args.preview_out)
    if args.preview and reply["ok"] and not args.json:
        output = _annotate_preview_size(output)

    if args.json:
        print(json.dumps(reply, ensure_ascii=False))
    else:
        print(output)
        if reply.get("snapshot"):
            print(f"[Project snapshot before this run] {reply['snapshot']}")

    if not reply["ok"] and args.auto_restore and reply.get("snapshot"):
        try:
            _auto_restore(pipe_name, reply["snapshot"], args.timeout, to_stderr=args.json)
        except (OSError, TimeoutError, ValueError) as exc:
            print(f"[Auto-restore failed] {exc}", file=sys.stderr)

    return EXIT_OK if reply["ok"] else EXIT_SCRIPT_FAILED


if __name__ == "__main__":
    sys.exit(main())
