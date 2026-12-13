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
import sys

EXIT_OK = 0
EXIT_SCRIPT_FAILED = 1
EXIT_UNREACHABLE = 2

PREVIEW_CODE = "\ncanvas.waitWhileRendering()\nprint(preview_canvas(max_width=500))\n"


def parse_args():
    parser = argparse.ArgumentParser(description="Run PyQGIS code in the open QGIS window.")
    parser.add_argument("script", nargs="?", help="UTF-8 Python file; '-' or omitted reads stdin")
    parser.add_argument("--preview", action="store_true", help="save a 500 px map image and print its path")
    parser.add_argument("--pipe", default="qgis_code_remote", help=argparse.SUPPRESS)
    return parser.parse_args()


def read_code(script, preview):
    """Return the code to send. ``--preview`` alone reads nothing from stdin."""
    if script and script != "-":
        with open(script, encoding="utf-8-sig") as f:
            code = f.read()
    elif script == "-" or not preview:
        code = sys.stdin.buffer.read().decode("utf-8-sig")
    else:
        code = ""
    return code + PREVIEW_CODE if preview else code


def send(pipe_name, code):
    """Send the code to QGIS and return its reply. Raise OSError if there is no full reply."""
    data = b""
    try:
        with open(rf"\\.\pipe\{pipe_name}", "r+b", buffering=0) as pipe:
            pipe.write((json.dumps({"code": code}) + "\n").encode("utf-8"))
            while not data.endswith(b"\n"):
                chunk = pipe.read(65536)
                if not chunk:
                    break
                data += chunk
    except OSError:
        # QGIS closes the pipe right after replying; that is fine if the reply is complete.
        if not data.endswith(b"\n"):
            raise
    if not data.endswith(b"\n"):
        raise OSError("QGIS closed the connection without a full reply")
    return json.loads(data.decode("utf-8"))


def main():
    args = parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    code = read_code(args.script, args.preview)

    try:
        reply = send(args.pipe, code)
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
