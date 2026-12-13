"""Let a local process (for example Claude Code in a terminal) run PyQGIS in this QGIS window.

Transport is a local socket (a named pipe on Windows) restricted to the current user; no network
port is opened. One request per connection: a JSON line ``{"code": "..."}``, answered by a JSON
line ``{"ok": bool, "output": str, "snapshot": str}``.

The server runs any code it receives, so it is off until the user enables it.
"""
import json

from qgis.PyQt.QtNetwork import QLocalServer, QLocalSocket

from .safety import classify_code_risk

PIPE_NAME = "qgis_code_remote"
_MAX_REQUEST_BYTES = 1_000_000


def _parse_code(request):
    """Extract the code string from one request line."""
    code = json.loads(request.decode("utf-8"))["code"]
    if not isinstance(code, str):
        raise TypeError("code must be a string")
    return code


class RemoteServer:
    def __init__(self, runtime, name=PIPE_NAME):
        self.runtime = runtime
        self.name = name
        self._server = None
        self._busy = False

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
        if self._server is not None:
            self._server.close()
            self._server.deleteLater()
            self._server = None

    def _accept(self):
        while self._server is not None and self._server.hasPendingConnections():
            sock = self._server.nextPendingConnection()
            buf = bytearray()
            sock.readyRead.connect(lambda s=sock, b=buf: self._read(s, b))
            sock.disconnected.connect(sock.deleteLater)
            if sock.bytesAvailable():
                self._read(sock, buf)

    def _read(self, sock, buf):
        buf.extend(bytes(sock.readAll()))
        if len(buf) > _MAX_REQUEST_BYTES:
            buf.clear()
            self._reply(sock, False, "Request is too large.")
            return
        if not buf.endswith(b"\n"):
            return  # wait for the rest of the line
        request = bytes(buf)
        buf.clear()
        try:
            code = _parse_code(request)
        except (ValueError, KeyError, TypeError) as exc:
            self._reply(sock, False, f"Bad request: {exc}")
            return
        self._run(sock, code)

    def _run(self, sock, code):
        # Executed code may spin the event loop; do not start a second script inside the first.
        if self._busy:
            self._reply(sock, False, "QGIS is still running the previous script.")
            return
        self._busy = True
        snapshot = ""
        try:
            snapshot = self._snapshot_if_risky(code)
            ok, output = self.runtime.execute(code)
        except Exception as exc:  # noqa: BLE001 - the client must always get an answer
            ok, output = False, f"QGIS could not run the script: {exc}"
        finally:
            self._busy = False
        self._reply(sock, ok, output, snapshot)

    def _snapshot_if_risky(self, code):
        """Return the path of a new project snapshot, or "" if none was taken."""
        if not classify_code_risk(code) or self.runtime.open_edit_layers():
            return ""
        return self.runtime.take_snapshot() or ""

    @staticmethod
    def _reply(sock, ok, output, snapshot=""):
        message = json.dumps({"ok": ok, "output": output, "snapshot": snapshot}) + "\n"
        sock.write(message.encode("utf-8"))
        sock.flush()
        sock.disconnectFromServer()
