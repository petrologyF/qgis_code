"""External control server and its command-line client."""
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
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

    def test_preview_width_and_preview_out_and_json(self):
        import json
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            src_png = Path(tmp) / "src.png"
            src_png.write_bytes(b"\x89PNG\r\n\x1a\nfake")
            dest_png = Path(tmp) / "sub" / "copied.png"
            self.runtime.execute.return_value = (True, str(src_png))
            self.assertTrue(self.server.start())
            code, out, err = self.run_client("", "--preview", "--preview-width", "320", "--preview-out", str(dest_png))
            self.assertEqual(code, 0, err)
            self.assertEqual(out.strip(), str(dest_png))
            self.assertEqual(dest_png.read_bytes(), b"\x89PNG\r\n\x1a\nfake")
            self.assertIn("preview_canvas(max_width=320)", self.runtime.execute.call_args[0][0])

            code2, out2, err2 = self.run_client("print(1)\n", "--json")
            self.assertEqual(code2, 0, err2)
            parsed = json.loads(out2.strip())
            self.assertTrue(parsed["ok"])

    def test_preview_prints_png_size_and_handles_invalid_png(self):
        import struct

        ihdr = struct.pack(">IIBBBBB", 120, 80, 8, 2, 0, 0, 0)
        tiny_png = b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + ihdr + b"\x00\x00\x00\x00"
        with tempfile.TemporaryDirectory() as tmp:
            src_png = Path(tmp) / "tiny.png"
            src_png.write_bytes(tiny_png)
            dest_png = Path(tmp) / "out.png"
            self.runtime.execute.return_value = (True, str(src_png))
            self.assertTrue(self.server.start())

            code, out, err = self.run_client("", "--preview")
            self.assertEqual(code, 0, err)
            self.assertEqual(out.strip(), f"{src_png} (120x80)")

            code_out, out_out, err_out = self.run_client("", "--preview", "--preview-out", str(dest_png))
            self.assertEqual(code_out, 0, err_out)
            self.assertEqual(out_out.strip(), f"{dest_png} (120x80)")

            code_json, out_json, err_json = self.run_client("", "--preview", "--json")
            self.assertEqual(code_json, 0, err_json)
            parsed = json.loads(out_json.strip())
            self.assertEqual(set(parsed.keys()), {"ok", "output", "snapshot"})
            self.assertEqual(parsed["output"], str(src_png))

            bad_png = Path(tmp) / "bad.png"
            bad_png.write_bytes(b"not-a-png")
            self.runtime.execute.return_value = (True, str(bad_png))
            code_bad, out_bad, err_bad = self.run_client("", "--preview")
            self.assertEqual(code_bad, 0, err_bad)
            self.assertEqual(out_bad.strip(), str(bad_png))

    def test_preview_extent_and_layer_flags_and_validation(self):
        self.assertTrue(self.server.start())
        code, _, err = self.run_client("", "--preview", "--preview-extent", "10,20,30,40")
        self.assertEqual(code, 0, err)
        self.assertIn(
            "preview_canvas(max_width=500, extent=[10.0, 20.0, 30.0, 40.0])",
            self.runtime.execute.call_args[0][0],
        )

        code_l, _, err_l = self.run_client("", "--preview", "--preview-layer", "roads")
        self.assertEqual(code_l, 0, err_l)
        self.assertIn(
            "preview_canvas(max_width=500, layer='roads')",
            self.runtime.execute.call_args[0][0],
        )

        code_mutex, _, err_mutex = self.run_client(
            "", "--preview", "--preview-extent", "0,0,1,1", "--preview-layer", "roads"
        )
        self.assertEqual(code_mutex, 2)
        self.assertIn("not allowed with argument", err_mutex)

        self.runtime.execute.reset_mock()
        for bad_ext in ("1,2,3", "a,b,c,d", "10,20,10,40", "1,2,3,nan"):
            with self.subTest(bad_ext=bad_ext):
                code_bad, _, err_bad = self.run_client("", "--preview", "--preview-extent", bad_ext)
                self.assertEqual(code_bad, 1)
                self.assertIn("--preview-extent", err_bad)
        self.runtime.execute.assert_not_called()

    def test_preview_extent_negative_values_and_implicit_preview(self):
        self.assertTrue(self.server.start())
        # Space form with negative first value and no explicit --preview
        code, _, err = self.run_client("", "--preview-extent", "-12.5,35.0,-12.0,35.5")
        self.assertEqual(code, 0, err)
        self.assertIn(
            "preview_canvas(max_width=500, extent=[-12.5, 35.0, -12.0, 35.5])",
            self.runtime.execute.call_args[0][0],
        )

        # Equals form with negative first value and no explicit --preview
        code_eq, _, err_eq = self.run_client("", "--preview-extent=-12.5,35.0,-12.0,35.5")
        self.assertEqual(code_eq, 0, err_eq)
        self.assertIn(
            "preview_canvas(max_width=500, extent=[-12.5, 35.0, -12.0, 35.5])",
            self.runtime.execute.call_args[0][0],
        )

        # --preview-layer implies --preview
        code_l, _, err_l = self.run_client("", "--preview-layer", "roads")
        self.assertEqual(code_l, 0, err_l)
        self.assertIn("preview_canvas(max_width=500, layer='roads')", self.runtime.execute.call_args[0][0])

    def test_preview_layout_flag_and_errors(self):
        import struct

        ihdr = struct.pack(">IIBBBBB", 200, 140, 8, 2, 0, 0, 0)
        tiny_png = b"\x89PNG\r\n\x1a\n" + struct.pack(">I", 13) + b"IHDR" + ihdr + b"\x00\x00\x00\x00"
        with tempfile.TemporaryDirectory() as tmp:
            layout_png = Path(tmp) / "layout_Map_1.png"
            layout_png.write_bytes(tiny_png)
            self.runtime.execute.return_value = (True, str(layout_png))
            self.assertTrue(self.server.start())

            # --preview-layout implies --preview and annotates WxH
            code, out, err = self.run_client("", "--preview-layout", "Map 1")
            self.assertEqual(code, 0, err)
            self.assertEqual(out.strip(), f"{layout_png} (200x140)")
            self.assertIn("preview_layout(name='Map 1', max_width=500)", self.runtime.execute.call_args[0][0])

            # Mutually exclusive with --preview-extent and --preview-layer
            for other_flag, other_val in (("--preview-extent", "0,0,1,1"), ("--preview-layer", "roads")):
                code_m, _, err_m = self.run_client("", "--preview-layout", "Map 1", other_flag, other_val)
                self.assertEqual(code_m, 2)
                self.assertIn("not allowed with argument", err_m)

            # Unknown layout -> clear error, exit 1
            self.runtime.execute.return_value = (False, "ValueError: Layout 'Missing' not found. Available: ['Map 1']")
            code_u, out_u, _ = self.run_client("", "--preview-layout", "Missing")
            self.assertEqual(code_u, 1)
            self.assertIn("Layout 'Missing' not found", out_u)

    def test_preview_layout_predictable_filename_and_cleanup(self):
        from qgis.core import QgsPrintLayout, QgsProcessingUtils, QgsProject
        from qgis_code.core.preview import preview_layout
        from qgis_code.core.snapshot import cleanup_temp_files

        project = QgsProject.instance()
        project.clear()
        layout = QgsPrintLayout(project)
        layout.initializeDefaults()
        layout.setName("My / Layout!")
        project.layoutManager().addLayout(layout)
        self.addCleanup(project.clear)

        temp_files = []
        expected = Path(QgsProcessingUtils.tempFolder()) / "layout_My_Layout.png"
        if expected.exists():
            expected.unlink()
        self.addCleanup(lambda: expected.exists() and expected.unlink())

        path1 = preview_layout(project, temp_files, name="My / Layout!", dpi=72)
        self.assertEqual(Path(path1), expected)
        self.assertTrue(expected.is_file())
        path2 = preview_layout(project, temp_files, name="My / Layout!", dpi=72)
        self.assertEqual(path1, path2)
        self.assertEqual(len(temp_files), 1)

        with tempfile.TemporaryDirectory() as tmp:
            stale = Path(tmp) / "layout_old.png"
            stale.write_bytes(b"png")
            old_t = time.time() - 7200
            os.utime(stale, (old_t, old_t))
            self.assertEqual(cleanup_temp_files(max_age_sec=3600, temp_dir=tmp), 1)
            self.assertFalse(stale.exists())

    def test_auto_restore_and_wait_and_on_state(self):
        import json

        states = []
        self.server.on_state = states.append
        self.runtime.execute.side_effect = [
            (False, "boom"),
            (True, "(True, 'Project state restored from snapshot.')"),
        ]
        self.assertTrue(self.server.start())
        code, out, _ = self.run_client("project.removeAllMapLayers()\n", "--auto-restore")
        self.assertEqual(code, 1)
        self.assertIn("Auto-restored snapshot", out)
        self.assertIn("restore_snapshot('snap.qgz')", self.runtime.execute.call_args_list[1][0][0])
        self.assertEqual(states, ["busy", "idle", "busy", "idle"])

        self.runtime.execute.side_effect = [
            (True, json.dumps({"id": "task1", "state": "pending", "text": ""})),
            (True, json.dumps({"id": "task1", "state": "ok", "text": "finished ok"})),
        ]
        code_w, out_w, err_w = self.run_client("", "--wait", "task1", "--wait-interval", "0.05")
        self.assertEqual(code_w, 0, err_w)
        self.assertEqual(out_w.strip(), "finished ok")

        self.runtime.execute.side_effect = [
            (True, json.dumps({"id": "task2", "state": "failed", "text": "task err"})),
        ]
        code_f, out_f, _ = self.run_client("", "--wait", "task2", "--wait-interval", "0.05")
        self.assertEqual(code_f, 1)
        self.assertEqual(out_f.strip(), "task err")

        self.runtime.execute.side_effect = None
        self.runtime.execute.return_value = (True, json.dumps({"id": "task3", "state": "pending", "text": ""}))
        code_t, _, err_t = self.run_client("", "--wait", "task3", "--wait-interval", "0.05", "--timeout", "0.1")
        self.assertEqual(code_t, 3)
        self.assertIn("Timed out", err_t)

    def test_two_servers_on_different_names_answer_independently(self):
        from qgis_code.core.remote import RemoteServer

        runtime_a = MagicMock()
        runtime_a.open_edit_layers.return_value = []
        runtime_a.execute.return_value = (True, "from_a")
        runtime_b = MagicMock()
        runtime_b.open_edit_layers.return_value = []
        runtime_b.execute.return_value = (True, "from_b")

        name_a = f"qgis_code_test_a_{os.getpid()}"
        name_b = f"qgis_code_test_b_{os.getpid()}"
        srv_a = RemoteServer(runtime_a, name=name_a)
        srv_b = RemoteServer(runtime_b, name=name_b)
        self.assertTrue(srv_a.start())
        self.addCleanup(srv_a.stop)
        self.assertTrue(srv_b.start())
        self.addCleanup(srv_b.stop)

        from qgis_code.client.qgis_remote import send

        res = {}

        def _call(pipe, out_key):
            res[out_key] = send(pipe, f"print({out_key!r})", timeout=5)

        ta = threading.Thread(target=_call, args=(name_a, "a"))
        tb = threading.Thread(target=_call, args=(name_b, "b"))
        ta.start()
        tb.start()
        end = time.time() + 10
        while (ta.is_alive() or tb.is_alive()) and time.time() < end:
            self.app.processEvents()
            time.sleep(0.01)
        ta.join(timeout=1)
        tb.join(timeout=1)
        self.assertEqual(res["a"]["output"], "from_a")
        self.assertEqual(res["b"]["output"], "from_b")


class SocketPathTest(unittest.TestCase):
    def test_socket_path_defaults_and_tmpdir(self):
        from qgis_code.client.qgis_remote import socket_path

        self.assertEqual(socket_path("qgis_code_remote", {}), "/tmp/qgis_code_remote")
        self.assertEqual(socket_path("qgis_code_remote", {"TMPDIR": ""}), "/tmp/qgis_code_remote")
        self.assertEqual(socket_path("qgis_code_remote", {"TMPDIR": "/var/tmp"}), "/var/tmp/qgis_code_remote")
        self.assertEqual(
            socket_path("qgis_code_remote_12", {"TMPDIR": "/var/folders/xx/T/"}),
            "/var/folders/xx/T/qgis_code_remote_12",
        )
        self.assertEqual(socket_path("qgis_code_remote", {"TMPDIR": "/"}), "/qgis_code_remote")


class PackagingAndSkillInstallTest(unittest.TestCase):
    def test_pyproject_version_matches_metadata(self):
        import configparser
        import re

        root = Path(__file__).resolve().parents[1]
        cfg = configparser.ConfigParser()
        cfg.read(root / "metadata.txt", encoding="utf-8")
        meta_version = cfg["general"]["version"].strip()

        pyproject_text = (root / "pyproject.toml").read_text(encoding="utf-8")
        match = re.search(r'^version\s*=\s*"([^"]+)"', pyproject_text, re.MULTILINE)
        self.assertIsNotNone(match, "version not found in pyproject.toml")
        self.assertEqual(match.group(1), meta_version)

    def test_install_skill_to_temp_dir_and_force(self):
        import contextlib
        import io
        import qgis_code.client.qgis_remote as qr

        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "skills"
            buf = io.StringIO()
            with unittest.mock.patch.object(sys, "argv", ["qgis_remote.py", "--install-skill", str(target)]), contextlib.redirect_stdout(buf):
                rc = qr.main()
            self.assertEqual(rc, qr.EXIT_OK)
            dest = target / "qgis-live"
            self.assertTrue((dest / "SKILL.md").is_file())
            self.assertTrue((dest / "references").is_dir())
            self.assertIn(str(dest), buf.getvalue())

            # Without --force, refuse to overwrite existing folder.
            extra = dest / "keep_me.txt"
            extra.write_text("keep", encoding="utf-8")
            err_buf = io.StringIO()
            with unittest.mock.patch.object(sys, "argv", ["qgis_remote.py", "--install-skill", str(target)]), contextlib.redirect_stderr(err_buf):
                rc2 = qr.main()
            self.assertEqual(rc2, qr.EXIT_SCRIPT_FAILED)
            self.assertIn("--force", err_buf.getvalue())

            # With --force, overwrite in place without deleting extra files.
            out_buf = io.StringIO()
            with unittest.mock.patch.object(sys, "argv", ["qgis_remote.py", "--install-skill", str(target), "--force"]), contextlib.redirect_stdout(out_buf):
                rc3 = qr.main()
            self.assertEqual(rc3, qr.EXIT_OK)
            self.assertTrue(extra.is_file())
            self.assertEqual(extra.read_text(encoding="utf-8"), "keep")


@unittest.skipUnless(os.name != "nt", "needs POSIX AF_UNIX")
class PosixSocketClientTest(unittest.TestCase):
    def test_send_and_list_over_unix_socket(self):
        import qgis_code.client.qgis_remote as qr

        with tempfile.TemporaryDirectory() as tmp:
            name = "qgis_code_remote_test"
            sock_file = Path(tmp) / name
            srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            srv.bind(str(sock_file))
            srv.listen(1)

            def _serve():
                conn, _ = srv.accept()
                with conn:
                    req = conn.recv(4096)
                    payload = json.loads(req.decode("utf-8"))
                    reply = json.dumps({"ok": True, "output": f"got:{payload['code']}", "snapshot": ""}) + "\n"
                    conn.sendall(reply.encode("utf-8"))

            t = threading.Thread(target=_serve, daemon=True)
            t.start()
            try:
                with unittest.mock.patch.dict(os.environ, {"TMPDIR": tmp}):
                    self.assertIn(name, qr.list_pipes())
                    reply = qr.send(name, "print(1)", timeout=5)
                    self.assertTrue(reply["ok"])
                    self.assertEqual(reply["output"], "got:print(1)")
            finally:
                srv.close()
                t.join(timeout=2)


class StaleCodeWarningTest(unittest.TestCase):
    def _run_main(self, argv, instances, live_pipes, disk_stamp, send_reply=None):
        import contextlib
        import io
        import qgis_code.client.qgis_remote as qr

        out_buf = io.StringIO()
        err_buf = io.StringIO()
        reply = send_reply or {"ok": True, "output": "ok", "snapshot": ""}
        with unittest.mock.patch.object(sys, "argv", argv), unittest.mock.patch.object(
            qr, "read_instances", return_value=instances
        ), unittest.mock.patch.object(
            qr, "list_pipes", return_value=live_pipes
        ), unittest.mock.patch.object(
            qr, "compute_code_stamp", return_value=disk_stamp
        ), unittest.mock.patch.object(
            qr, "read_code", return_value="print(1)\n"
        ), unittest.mock.patch.object(
            qr, "send", return_value=reply
        ), contextlib.redirect_stdout(out_buf), contextlib.redirect_stderr(err_buf):
            rc = qr.main()
        return rc, out_buf.getvalue(), err_buf.getvalue()

    def test_warns_when_selected_instance_is_older(self):
        import qgis_code.client.qgis_remote as qr

        inst = {"pid": 11, "pipe": "qgis_code_remote_11", "project_path": "", "project_title": "", "started": "", "code_stamp": 100.0}
        rc, out, err = self._run_main(["qgis_remote.py", "-"], [inst], ["qgis_code_remote_11"], 105.0)
        self.assertEqual(rc, qr.EXIT_OK)
        self.assertEqual(out.strip(), "ok")
        self.assertEqual(err.strip(), qr.STALE_CODE_WARNING)

    def test_no_warning_when_equal_missing_or_outside_plugin_dir(self):
        import qgis_code.client.qgis_remote as qr

        inst_eq = {"pid": 11, "pipe": "qgis_code_remote_11", "project_path": "", "project_title": "", "started": "", "code_stamp": 100.0}
        rc, _, err = self._run_main(["qgis_remote.py", "-"], [inst_eq], ["qgis_code_remote_11"], 100.0)
        self.assertEqual(rc, qr.EXIT_OK)
        self.assertEqual(err, "")

        # Within 1.0s tolerance -> no warning
        rc_tol, _, err_tol = self._run_main(["qgis_remote.py", "-"], [inst_eq], ["qgis_code_remote_11"], 101.0)
        self.assertEqual(rc_tol, qr.EXIT_OK)
        self.assertEqual(err_tol, "")

        # Missing code_stamp (old plugin) -> no warning
        inst_old = {"pid": 12, "pipe": "qgis_code_remote_12", "project_path": "", "project_title": "", "started": ""}
        rc_old, _, err_old = self._run_main(["qgis_remote.py", "-"], [inst_old], ["qgis_code_remote_12"], 200.0)
        self.assertEqual(rc_old, qr.EXIT_OK)
        self.assertEqual(err_old, "")

        # Client not in a plugin dir (disk_stamp is None) -> no warning
        rc_none, _, err_none = self._run_main(["qgis_remote.py", "-"], [inst_eq], ["qgis_code_remote_11"], None)
        self.assertEqual(rc_none, qr.EXIT_OK)
        self.assertEqual(err_none, "")

    def test_list_plain_and_json_stale_reporting(self):
        import qgis_code.client.qgis_remote as qr

        instances = [
            {"pid": 1, "pipe": "qgis_code_remote_1", "project_path": "a.qgz", "project_title": "A", "started": "", "code_stamp": 100.0},
            {"pid": 2, "pipe": "qgis_code_remote_2", "project_path": "b.qgz", "project_title": "B", "started": "", "code_stamp": 105.0},
            {"pid": 3, "pipe": "qgis_code_remote_3", "project_path": "c.qgz", "project_title": "C", "started": ""},
        ]
        live = ["qgis_code_remote_1", "qgis_code_remote_2", "qgis_code_remote_3"]

        rc, out_tsv, err_tsv = self._run_main(["qgis_remote.py", "--list"], instances, live, 105.0)
        self.assertEqual(rc, qr.EXIT_OK)
        self.assertEqual(
            out_tsv.splitlines(),
            [
                "1\tA\ta.qgz\tqgis_code_remote_1",
                "2\tB\tb.qgz\tqgis_code_remote_2",
                "3\tC\tc.qgz\tqgis_code_remote_3",
            ],
        )
        self.assertEqual(err_tsv.splitlines(), [qr.STALE_CODE_WARNING])

        rc_j, out_json, err_json = self._run_main(["qgis_remote.py", "--list", "--json"], instances, live, 105.0)
        self.assertEqual(rc_j, qr.EXIT_OK)
        parsed = json.loads(out_json)
        self.assertEqual([e["stale"] for e in parsed], [True, False, False])
        self.assertEqual(err_json.splitlines(), [qr.STALE_CODE_WARNING])


if __name__ == "__main__":
    unittest.main()
