"""Let a local process (for example Claude Code in a terminal) run PyQGIS in this QGIS window.

Transport is a local socket (a named pipe on Windows) restricted to the current user; no network
port is opened. One request per connection: a JSON line ``{"code": "..."}``, answered by a JSON
line ``{"ok": bool, "output": str, "snapshot": str}``.

The server runs any code it receives, so it is off until the user enables it.
"""
import json

from qgis.PyQt.QtNetwork import QLocalServer, QLocalSocket

from .safety import classify_mutation_risk, classify_security_risk

PIPE_NAME = "qgis_code_remote"
_MAX_REQUEST_BYTES = 1_000_000


def _parse_request(request):
    """Extract (code, preview) from one request line."""
    payload = json.loads(request.decode("utf-8"))
    code = payload["code"]
    if not isinstance(code, str):
        raise TypeError("code must be a string")
    return code, bool(payload.get("preview", False))


class RemoteServer:
    def __init__(self, runtime, name=PIPE_NAME, safe_mode=False):
        self.runtime = runtime
        self.name = name
        self.safe_mode = safe_mode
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
                pass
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
            code, preview = _parse_request(request)
        except (ValueError, KeyError, TypeError) as exc:
            self._rejected.add(sock)
            self._reply(sock, False, f"Bad request: {exc}", abort=True)
            return
        self._run(sock, code, preview=preview)

    def _is_safe_mode(self):
        return bool(self.safe_mode()) if callable(self.safe_mode) else bool(self.safe_mode)

    def _run(self, sock, code, preview=False):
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
        snapshot = ""
        warning = ""
        try:
            snapshot, warning = self._snapshot_if_risky(code)
            if code.strip() or not preview:
                ok, output = self.runtime.execute(code)
            else:
                ok, output = True, ""
            if preview and ok:
                p_ok, p_out = self.runtime.execute(
                    "canvas.waitWhileRendering()\nprint(preview_canvas(max_width=500))\n"
                )
                ok = ok and p_ok
                output = (output + "\n" + p_out).strip() if output else p_out
            if warning:
                output = (output + "\n" + warning).strip()
        except Exception as exc:  # noqa: BLE001 - the client must always get an answer
            ok, output = False, f"QGIS could not run the script: {exc}"
        finally:
            self._busy = False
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
            pass
