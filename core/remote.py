"""Let a local process (for example Claude Code in a terminal) run PyQGIS in this QGIS window.

Transport is a local socket (a named pipe on Windows) restricted to the current user; no network
port is opened. One request per connection: a JSON line ``{"code": "..."}``, answered by a JSON
line ``{"ok": bool, "output": str, "snapshot": str}``.

The server runs any code it receives, so it is off until the user enables it.
"""
import json
import math

from qgis.core import Qgis, QgsMessageLog
from qgis.PyQt.QtNetwork import QLocalServer, QLocalSocket

from .constants import (
    DEFAULT_PREVIEW_WIDTH as _DEFAULT_PREVIEW_WIDTH,
    LOG_TAG,
    MAX_REQUEST_BYTES as _MAX_REQUEST_BYTES,
    PIPE_NAME,
)
from .logging_util import log_warning
from .safety import classify_mutation_risk, classify_security_risk


def _parse_request(request):
    """Extract (code, preview, preview_width, preview_extent, preview_layer, preview_layout) from one request line."""
    payload = json.loads(request.decode("utf-8"))
    code = payload["code"]
    if not isinstance(code, str):
        raise TypeError("code must be a string")
    preview = bool(payload.get("preview", False))
    raw_width = payload.get("preview_width", _DEFAULT_PREVIEW_WIDTH)
    if isinstance(raw_width, bool):
        raise TypeError("preview_width must be an integer")
    preview_width = int(raw_width)
    if preview_width <= 0:
        raise ValueError("preview_width must be positive")
    raw_extent = payload.get("preview_extent", None)
    preview_extent = None
    if raw_extent is not None:
        if not isinstance(raw_extent, list) or len(raw_extent) != 4:
            raise ValueError("preview_extent must be a 4-element list")
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in raw_extent):
            raise TypeError("preview_extent coordinates must be numbers")
        preview_extent = [float(v) for v in raw_extent]
        if not all(math.isfinite(v) for v in preview_extent):
            raise ValueError("preview_extent coordinates must be finite")
        if preview_extent[0] >= preview_extent[2] or preview_extent[1] >= preview_extent[3]:
            raise ValueError("preview_extent requires xmin < xmax and ymin < ymax")
    raw_layer = payload.get("preview_layer", None)
    preview_layer = None
    if raw_layer is not None:
        if not isinstance(raw_layer, str) or not raw_layer:
            raise ValueError("preview_layer must be a non-empty string")
        preview_layer = raw_layer
    raw_layout = payload.get("preview_layout", None)
    preview_layout = None
    if raw_layout is not None:
        if not isinstance(raw_layout, str) or not raw_layout:
            raise ValueError("preview_layout must be a non-empty string")
        preview_layout = raw_layout
    if sum(x is not None for x in (preview_extent, preview_layer, preview_layout)) > 1:
        raise ValueError("preview_extent, preview_layer, and preview_layout are mutually exclusive")
    return code, preview, preview_width, preview_extent, preview_layer, preview_layout


class RemoteServer:
    def __init__(self, runtime, name=PIPE_NAME, safe_mode=False, on_state=None):
        self.runtime = runtime
        self.name = name
        self.safe_mode = safe_mode
        self.on_state = on_state
        self._server = None
        self._busy = False
        self._sockets = set()
        self._rejected = set()

    def start(self):
        """Listen for requests. Return False if the name is taken or listening fails."""
        if self._server is not None:
            return True
        probe = QLocalSocket()
        probe.connectToServer(self.name)
        if probe.waitForConnected(200):  # another QGIS window already serves this name
            probe.abort()
            return False
        server = QLocalServer()
        server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        if not server.listen(self.name):
            return False
        server.newConnection.connect(self._accept)
        self._server = server
        return True

    def stop(self):
        for sock in list(self._sockets):
            try:
                sock.setParent(None)
                sock.abort()
            except RuntimeError:
                pass  # Qt socket may already be deleted during shutdown
        self._sockets.clear()
        self._rejected.clear()
        if self._server is not None:
            self._server.close()
            self._server.deleteLater()
            self._server = None

    def _on_disconnected(self, sock):
        self._sockets.discard(sock)
        self._rejected.discard(sock)
        sock.deleteLater()

    def _accept(self):
        while self._server is not None and self._server.hasPendingConnections():
            sock = self._server.nextPendingConnection()
            self._sockets.add(sock)
            buf = bytearray()
            sock.readyRead.connect(lambda s=sock, b=buf: self._read(s, b))
            sock.disconnected.connect(lambda s=sock: self._on_disconnected(s))
            if sock.bytesAvailable():
                self._read(sock, buf)

    def _read(self, sock, buf):
        if sock in self._rejected:
            sock.readAll()
            return
        buf.extend(bytes(sock.readAll()))
        if len(buf) > _MAX_REQUEST_BYTES:
            buf.clear()
            self._rejected.add(sock)
            self._reply(sock, False, "Request is too large.", abort=True)
            return
        if not buf.endswith(b"\n"):
            return  # wait for the rest of the line
        request = bytes(buf)
        buf.clear()
        try:
            code, preview, preview_width, preview_extent, preview_layer, preview_layout = _parse_request(request)
        except (ValueError, KeyError, TypeError) as exc:
            self._rejected.add(sock)
            self._reply(sock, False, f"Bad request: {exc}", abort=True)
            return
        self._run(
            sock,
            code,
            preview=preview,
            preview_width=preview_width,
            preview_extent=preview_extent,
            preview_layer=preview_layer,
            preview_layout=preview_layout,
        )

    def _is_safe_mode(self):
        return bool(self.safe_mode()) if callable(self.safe_mode) else bool(self.safe_mode)

    def _notify_state(self, state):
        if self.on_state is not None:
            try:
                self.on_state(state)
            except Exception as exc:  # noqa: BLE001 - callback isolation
                log_warning(f"on_state callback failed: {exc}")

    @staticmethod
    def _log_run(code, ok):
        snippet = " ".join(code.strip().splitlines())[:200] or "<preview>"
        status = "ok" if ok else "fail"
        level = Qgis.Info if ok else Qgis.Warning
        try:
            QgsMessageLog.logMessage(f"[{status}] {snippet}", LOG_TAG, level)
        except Exception:  # noqa: BLE001 - QgsMessageLog may be unavailable outside QGIS
            pass

    def _run(
        self,
        sock,
        code,
        preview=False,
        preview_width=_DEFAULT_PREVIEW_WIDTH,
        preview_extent=None,
        preview_layer=None,
        preview_layout=None,
    ):
        # Executed code may spin the event loop; do not start a second script inside the first.
        if self._busy:
            self._reply(sock, False, "QGIS is still running the previous script.")
            return
        if self._is_safe_mode():
            sec_reason = classify_security_risk(code)
            if sec_reason:
                self._reply(
                    sock,
                    False,
                    f"Blocked by safe mode: {sec_reason}.",
                )
                return
        self._busy = True
        self._notify_state("busy")
        snapshot = ""
        warning = ""
        ok = False
        try:
            snapshot, warning = self._snapshot_if_risky(code)
            if code.strip() or not preview:
                ok, output = self.runtime.execute(code)
            else:
                ok, output = True, ""
            if preview and ok:
                if preview_layout is not None:
                    p_ok, p_out = self.runtime.execute(
                        f"print(preview_layout(name={preview_layout!r}, max_width={int(preview_width)}))\n"
                    )
                else:
                    preview_args = [f"max_width={int(preview_width)}"]
                    if preview_extent is not None:
                        preview_args.append(f"extent={preview_extent!r}")
                    if preview_layer is not None:
                        preview_args.append(f"layer={preview_layer!r}")
                    p_ok, p_out = self.runtime.execute(
                        f"canvas.waitWhileRendering()\nprint(preview_canvas({', '.join(preview_args)}))\n"
                    )
                ok = ok and p_ok
                output = (output + "\n" + p_out).strip() if output else p_out
            if warning:
                output = (output + "\n" + warning).strip()
        except Exception as exc:  # noqa: BLE001 - the client must always get an answer
            ok, output = False, f"QGIS could not run the script: {exc}"
        finally:
            self._busy = False
            self._notify_state("idle")
        self._log_run(code, ok)
        self._reply(sock, ok, output, snapshot)

    def _snapshot_if_risky(self, code):
        """Return (snapshot_path, warning_text) for risky code."""
        if not (classify_security_risk(code) or classify_mutation_risk(code)):
            return "", ""
        edit_layers = self.runtime.open_edit_layers()
        if edit_layers:
            names = ", ".join(edit_layers)
            return "", f"[Warning] Snapshot skipped: unsaved edit buffer on {names}."
        return self.runtime.take_snapshot() or "", ""

    @staticmethod
    def _reply(sock, ok, output, snapshot="", abort=False):
        message = json.dumps({"ok": ok, "output": output, "snapshot": snapshot}) + "\n"
        try:
            sock.write(message.encode("utf-8"))
            sock.flush()
            if abort:
                sock.abort()
            else:
                sock.disconnectFromServer()
        except RuntimeError:
            pass  # Qt socket may already be disconnected or deleted
