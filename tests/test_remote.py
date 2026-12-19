"""External control server and its command-line client. Skipped without QGIS or outside Windows."""
import os
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from qgis.core import QgsApplication

    HAS_QGIS = True
except ImportError:  # pure Python environment
    HAS_QGIS = False

CLIENT = Path(__file__).resolve().parents[1] / "client" / "qgis_remote.py"


@unittest.skipUnless(HAS_QGIS and os.name == "nt", "needs QGIS Python on Windows")
class RemoteServerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QgsApplication.instance() or QgsApplication([], True)

    def setUp(self):
        from qgis_code.core.remote import RemoteServer

        self.name = f"qgis_code_test_{os.getpid()}"
        self.runtime = MagicMock()
        self.runtime.open_edit_layers.return_value = []
        self.runtime.take_snapshot.return_value = "snap.qgz"
        self.runtime.execute.return_value = (True, "結果 ok")
        self.server = RemoteServer(self.runtime, name=self.name)

    def tearDown(self):
        self.server.stop()

    def test_preview_flag_needs_no_script(self):
        self.assertTrue(self.server.start())
        code, _, err = self.run_client("", "--preview")
        self.assertEqual(code, 0, err)
        self.assertIn("preview_canvas(max_width=500)", self.runtime.execute.call_args[0][0])

    def run_client(self, code, *flags):
        proc = subprocess.Popen(
            [sys.executable, str(CLIENT), "--pipe", self.name, *flags],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        proc.stdin.write(code.encode("utf-8"))
        proc.stdin.close()
        end = time.time() + 20
        while proc.poll() is None and time.time() < end:
            self.app.processEvents()
            time.sleep(0.01)
        if proc.poll() is None:
            proc.kill()
            self.fail("client did not finish")
        out, err = proc.stdout.read().decode("utf-8"), proc.stderr.read().decode("utf-8")
        proc.stdout.close()
        proc.stderr.close()
        return proc.returncode, out, err

    def test_runs_code_and_returns_output(self):
        self.assertTrue(self.server.start())
        code, out, err = self.run_client("print('日本語')\n")
        self.assertEqual(code, 0, err)
        self.assertIn("結果 ok", out)
        self.runtime.execute.assert_called_once_with("print('日本語')\n")
        self.runtime.take_snapshot.assert_not_called()

    def test_risky_code_takes_a_snapshot_first(self):
        self.assertTrue(self.server.start())
        code, out, _ = self.run_client("project.removeAllMapLayers()\n")
        self.assertEqual(code, 0)
        self.assertIn("snap.qgz", out)

    def test_failure_sets_exit_code(self):
        self.runtime.execute.return_value = (False, "boom")
        self.assertTrue(self.server.start())
        code, out, _ = self.run_client("raise ValueError()\n")
        self.assertEqual(code, 1)
        self.assertIn("boom", out)

    def test_client_explains_when_server_is_off(self):
        code, _, err = self.run_client("print(1)\n")
        self.assertEqual(code, 2)
        self.assertIn("Allow external control", err)

    def test_second_server_on_same_name_is_refused(self):
        from qgis_code.core.remote import RemoteServer

        self.assertTrue(self.server.start())
        other = RemoteServer(self.runtime, name=self.name)
        self.assertFalse(other.start())

    def test_oversized_request_rejected_before_pipe(self):
        from qgis_code.client.qgis_remote import MAX_REQUEST_BYTES, send

        with self.assertRaises(ValueError):
            send(self.name, "x" * (MAX_REQUEST_BYTES + 100))

    def test_edit_buffer_warning_emitted_on_risky_code(self):
        self.runtime.open_edit_layers.return_value = ["roads"]
        self.assertTrue(self.server.start())
        code, out, _ = self.run_client("project.removeAllMapLayers()\n")
        self.assertEqual(code, 0)
        self.assertIn("unsaved edit buffer on roads", out)
        self.runtime.take_snapshot.assert_not_called()

    def test_stop_detaches_active_sockets_and_timeout_returns_distinct_exit(self):
        import qgis_code.client.qgis_remote as qr

        self.assertTrue(self.server.start())
        self.server.stop()
        self.assertEqual(len(self.server._sockets), 0)

        with unittest.mock.patch.object(qr, "send", side_effect=TimeoutError("timed out")):
            with unittest.mock.patch.object(sys, "argv", ["qgis_remote.py", "-"]), unittest.mock.patch.object(
                qr, "read_code", return_value="print(1)"
            ):
                self.assertEqual(qr.main(), qr.EXIT_TIMEOUT)

    def test_write_all_handles_partial_writes(self):
        from qgis_code.client.qgis_remote import _write_all

        chunks = []

        class PartialPipe:
            def write(self, data):
                n = min(3, len(data))
                chunks.append(bytes(data[:n]))
                return n

        _write_all(PartialPipe(), b"abcdefghij")
        self.assertEqual(b"".join(chunks), b"abcdefghij")

    def test_mutation_risk_triggers_snapshot(self):
        self.assertTrue(self.server.start())
        code, out, _ = self.run_client("layer.setRenderer(r)\n")
        self.assertEqual(code, 0)
        self.assertIn("snap.qgz", out)
        self.runtime.take_snapshot.assert_called_once()

    def test_safe_mode_blocks_security_risk_without_executing(self):
        self.server.safe_mode = True
        self.assertTrue(self.server.start())
        for risky in ("import os\nos.system('dir')\n", "open('out.txt', 'w').write('x')\n"):
            with self.subTest(risky=risky):
                code, out, err = self.run_client(risky)
                self.assertEqual(code, 1)
                self.assertIn("Blocked by safe mode", out + err)
                self.runtime.execute.assert_not_called()
                self.runtime.take_snapshot.assert_not_called()

    def test_safe_mode_allows_qgis_mutation_and_read_only(self):
        flag = [True]
        self.server.safe_mode = lambda: flag[0]
        self.assertTrue(self.server.start())
        code, out, err = self.run_client("processing.run('native:buffer', {})\n")
        self.assertEqual(code, 0, err)
        self.assertIn("snap.qgz", out)
        self.runtime.execute.assert_called_once()

        # Callable safe_mode can be toggled dynamically.
        flag[0] = False
        code2, _, err2 = self.run_client("import os\nos.system('dir')\n")
        self.assertEqual(code2, 0, err2)
        self.assertEqual(self.runtime.execute.call_count, 2)


if __name__ == "__main__":
    unittest.main()
