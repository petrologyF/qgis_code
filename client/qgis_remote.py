"""Run PyQGIS code in the open QGIS window (Windows, standard library only).

Usage:
    python qgis_remote.py script.py
    python qgis_remote.py < script.py
    python qgis_remote.py --preview        (save a small map image and print its path)
    python qgis_remote.py - --preview < script.py   (run the script, then the image)

Requires the QGIS_code plugin with "Allow external control" enabled.
Exit code: 0 success, 1 the script failed, 2 QGIS could not be reached.
"""
import argparse
import json
import os
import sys
import threading

EXIT_OK = 0
EXIT_SCRIPT_FAILED = 1
EXIT_UNREACHABLE = 2
EXIT_TIMEOUT = 3

PIPE_PREFIX = "qgis_code_remote"
MAX_REQUEST_BYTES = 1_000_000
DEFAULT_TIMEOUT_SEC = 130


def list_pipes():
    """Return active qgis_code_remote* named pipes on Windows."""
    try:
        return sorted(name for name in os.listdir(r"\\.\pipe") if name.startswith(PIPE_PREFIX))
    except OSError:
        return []


def parse_args():
    parser = argparse.ArgumentParser(description="Run PyQGIS code in the open QGIS window.")
    parser.add_argument("script", nargs="?", help="UTF-8 Python file; '-' or omitted reads stdin")
    parser.add_argument("--preview", action="store_true", help="save a 500 px map image and print its path")
    parser.add_argument("--list", action="store_true", help="list active QGIS_code pipes and exit")
    parser.add_argument("--pid", type=int, help="target a specific QGIS process PID")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_SEC, help="reply timeout in seconds")
    parser.add_argument("--pipe", default=PIPE_PREFIX, help=argparse.SUPPRESS)
    return parser.parse_args()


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


def send(pipe_name, code, preview=False, timeout=DEFAULT_TIMEOUT_SEC):
    """Send the code to QGIS and return its reply. Raise OSError/TimeoutError/ValueError on failure."""
    payload = (json.dumps({"code": code, "preview": bool(preview)}) + "\n").encode("utf-8")
    if len(payload) > MAX_REQUEST_BYTES:
        raise ValueError("Request is too large.")
    result = {}

    def _worker():
        data = b""
        try:
            with open(rf"\\.\pipe\{pipe_name}", "r+b", buffering=0) as pipe:
                _write_all(pipe, payload)
                while not data.endswith(b"\n"):
                    chunk = pipe.read(65536)
                    if not chunk:
                        break
                    data += chunk
        except OSError as exc:
            # QGIS closes the pipe right after replying; that is fine if the reply is complete.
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


def main():
    args = parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")

    if args.list:
        for name in list_pipes():
            print(name)
        return EXIT_OK

    pipe_name = f"{PIPE_PREFIX}_{args.pid}" if args.pid is not None else args.pipe
    try:
        code = read_code(args.script, args.preview)
    except (UnicodeDecodeError, OSError) as exc:
        print(f"Cannot read script: {exc}", file=sys.stderr)
        return EXIT_SCRIPT_FAILED

    try:
        reply = send(pipe_name, code, preview=args.preview, timeout=args.timeout)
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

    print(reply["output"])
    if reply.get("snapshot"):
        print(f"[Project snapshot before this run] {reply['snapshot']}")
    return EXIT_OK if reply["ok"] else EXIT_SCRIPT_FAILED


if __name__ == "__main__":
    sys.exit(main())
