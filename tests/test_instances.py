"""Pure-Python tests for multi-instance registry and client selection."""
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from qgis_code.client import qgis_remote as qr
from qgis_code.core import instances as core_instances


def _args(pipe=None, pid=None, project=None):
    return SimpleNamespace(pipe=pipe, pid=pid, project=project)


class InstanceRegistryTest(unittest.TestCase):
    def test_write_read_remove_and_client_agreement(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = core_instances.write_instance(
                1234,
                "qgis_code_remote_1234",
                project_path=r"C:\data\field_map.qgz",
                project_title="Field Map",
                directory=tmp,
            )
            self.assertEqual(path.name, "1234.json")
            self.assertEqual(list(Path(tmp).glob("*.tmp")), [])

            core_entries = core_instances.read_instances(directory=tmp)
            client_entries = qr.read_instances(directory=tmp)
            self.assertEqual(core_entries, client_entries)
            self.assertEqual(len(core_entries), 1)
            self.assertEqual(core_entries[0]["pid"], 1234)
            self.assertEqual(core_entries[0]["pipe"], "qgis_code_remote_1234")
            self.assertEqual(core_entries[0]["project_path"], r"C:\data\field_map.qgz")
            self.assertEqual(core_entries[0]["project_title"], "Field Map")
            self.assertTrue(core_entries[0]["started"])

            core_instances.remove_instance(1234, directory=tmp)
            self.assertEqual(core_instances.read_instances(directory=tmp), [])
            core_instances.remove_instance(1234, directory=tmp)  # idempotent

    def test_skips_corrupt_and_invalid_files_and_prunes_stale(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "bad_json.json").write_text("{not valid json", encoding="utf-8")
            (d / "not_dict.json").write_text("[1, 2, 3]", encoding="utf-8")
            (d / "bad_pid.json").write_text(json.dumps({"pid": True, "pipe": "x"}), encoding="utf-8")
            core_instances.write_instance(100, "qgis_code_remote_100", directory=d)
            core_instances.write_instance(200, "qgis_code_remote_200", directory=d)

            entries = core_instances.read_instances(directory=d)
            self.assertEqual([e["pid"] for e in entries], [100, 200])
            self.assertEqual(qr.read_instances(directory=d), entries)

            removed = core_instances.prune_stale_instances(["qgis_code_remote_200"], directory=d)
            self.assertEqual(removed, 1)
            self.assertEqual([e["pid"] for e in core_instances.read_instances(directory=d)], [200])

    def test_atomic_write_leaves_no_temp_file_on_replace_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            with patch("qgis_code.core.instances.os.replace", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    core_instances.write_instance(55, "qgis_code_remote_55", directory=tmp)
            self.assertEqual(list(Path(tmp).iterdir()), [])


class SelectPipeTest(unittest.TestCase):
    def setUp(self):
        self.inst_a = {
            "pid": 101,
            "pipe": "qgis_code_remote_101",
            "project_path": "C:/work/alpha/site_a.qgz",
            "project_title": "Alpha Survey",
            "started": "2026-01-01T00:00:00+00:00",
        }
        self.inst_b = {
            "pid": 202,
            "pipe": "qgis_code_remote_202",
            "project_path": "C:/work/beta/site_b.qgz",
            "project_title": "Beta Mapping",
            "started": "2026-01-01T00:01:00+00:00",
        }

    def test_auto_zero_one_two_live_instances(self):
        # 0 live -> legacy fallback pipe name
        pipe, code, _ = qr.select_pipe(_args(), {}, [self.inst_a], [])
        self.assertEqual((pipe, code), ("qgis_code_remote", qr.EXIT_OK))

        # 1 live (second registry entry is stale) -> selects the live one
        pipe, code, _ = qr.select_pipe(_args(), {}, [self.inst_a, self.inst_b], ["qgis_code_remote_202"])
        self.assertEqual((pipe, code), ("qgis_code_remote_202", qr.EXIT_OK))

        # 2 live -> EXIT_AMBIGUOUS with table
        pipe, code, msg = qr.select_pipe(
            _args(), {}, [self.inst_a, self.inst_b], ["qgis_code_remote_101", "qgis_code_remote_202"]
        )
        self.assertIsNone(pipe)
        self.assertEqual(code, qr.EXIT_AMBIGUOUS)
        self.assertIn("101", msg)
        self.assertIn("202", msg)
        self.assertIn("Alpha Survey", msg)

    def test_selector_priority_order(self):
        live = ["qgis_code_remote_101", "qgis_code_remote_202"]
        instances = [self.inst_a, self.inst_b]

        # --pipe beats --pid, env, --project
        pipe, code, _ = qr.select_pipe(
            _args(pipe="custom_pipe", pid=101, project="Beta"),
            {"QGIS_REMOTE_PIPE": "env_pipe", "QGIS_REMOTE_PID": "202"},
            instances,
            live,
        )
        self.assertEqual((pipe, code), ("custom_pipe", qr.EXIT_OK))

        # --pid beats env and --project
        pipe, code, _ = qr.select_pipe(
            _args(pid=101, project="Beta"),
            {"QGIS_REMOTE_PIPE": "env_pipe", "QGIS_REMOTE_PID": "202"},
            instances,
            live,
        )
        self.assertEqual((pipe, code), ("qgis_code_remote_101", qr.EXIT_OK))

        # QGIS_REMOTE_PIPE beats QGIS_REMOTE_PID and --project
        pipe, code, _ = qr.select_pipe(
            _args(project="Beta"),
            {"QGIS_REMOTE_PIPE": "env_pipe", "QGIS_REMOTE_PID": "101"},
            instances,
            live,
        )
        self.assertEqual((pipe, code), ("env_pipe", qr.EXIT_OK))

        # QGIS_REMOTE_PID beats --project
        pipe, code, _ = qr.select_pipe(
            _args(project="Beta"),
            {"QGIS_REMOTE_PID": "101"},
            instances,
            live,
        )
        self.assertEqual((pipe, code), ("qgis_code_remote_101", qr.EXIT_OK))

        # Invalid QGIS_REMOTE_PID returns EXIT_SCRIPT_FAILED
        pipe, code, msg = qr.select_pipe(_args(), {"QGIS_REMOTE_PID": "not_int"}, instances, live)
        self.assertIsNone(pipe)
        self.assertEqual(code, qr.EXIT_SCRIPT_FAILED)
        self.assertIn("QGIS_REMOTE_PID", msg)

    def test_project_matching_and_ambiguity(self):
        live = ["qgis_code_remote_101", "qgis_code_remote_202"]
        instances = [self.inst_a, self.inst_b]

        # Normalized exact path
        pipe, code, _ = qr.select_pipe(_args(project=r"C:\work\alpha\site_a.qgz"), {}, instances, live)
        self.assertEqual((pipe, code), ("qgis_code_remote_101", qr.EXIT_OK))

        # Case-insensitive title substring
        pipe, code, _ = qr.select_pipe(_args(project="beta"), {}, instances, live)
        self.assertEqual((pipe, code), ("qgis_code_remote_202", qr.EXIT_OK))

        # Case-insensitive basename substring
        pipe, code, _ = qr.select_pipe(_args(project="SITE_A"), {}, instances, live)
        self.assertEqual((pipe, code), ("qgis_code_remote_101", qr.EXIT_OK))

        # Ambiguous project match -> EXIT_AMBIGUOUS
        pipe, code, _ = qr.select_pipe(_args(project="site_"), {}, instances, live)
        self.assertIsNone(pipe)
        self.assertEqual(code, qr.EXIT_AMBIGUOUS)

        # No match -> EXIT_UNREACHABLE
        pipe, code, _ = qr.select_pipe(_args(project="gamma"), {}, instances, live)
        self.assertIsNone(pipe)
        self.assertEqual(code, qr.EXIT_UNREACHABLE)

    def test_main_ambiguous_exits_4_without_sending(self):
        instances = [self.inst_a, self.inst_b]
        live = ["qgis_code_remote_101", "qgis_code_remote_202"]
        err_buf = io.StringIO()
        with patch.object(sys, "argv", ["qgis_remote.py", "-"]), patch.object(
            qr, "read_instances", return_value=instances
        ), patch.object(qr, "list_pipes", return_value=live), patch.object(
            qr, "send"
        ) as mock_send, contextlib.redirect_stderr(err_buf):
            rc = qr.main()
        self.assertEqual(rc, qr.EXIT_AMBIGUOUS)
        mock_send.assert_not_called()
        self.assertIn("101", err_buf.getvalue())
        self.assertIn("202", err_buf.getvalue())


class ListCommandTest(unittest.TestCase):
    def test_list_tsv_and_json_with_legacy_pipe(self):
        instances = [
            {
                "pid": 101,
                "pipe": "qgis_code_remote_101",
                "project_path": "C:/work/a.qgz",
                "project_title": "Project A",
                "started": "2026-01-01T00:00:00+00:00",
            },
            {
                "pid": 999,
                "pipe": "qgis_code_remote_999",
                "project_path": "C:/work/stale.qgz",
                "project_title": "Stale",
                "started": "2026-01-01T00:00:00+00:00",
            },
        ]
        live = ["qgis_code_remote", "qgis_code_remote_101"]

        out_tsv = io.StringIO()
        with patch.object(sys, "argv", ["qgis_remote.py", "--list"]), patch.object(
            qr, "read_instances", return_value=instances
        ), patch.object(qr, "list_pipes", return_value=live), contextlib.redirect_stdout(out_tsv):
            rc = qr.main()
        self.assertEqual(rc, qr.EXIT_OK)
        lines = out_tsv.getvalue().splitlines()
        self.assertEqual(lines, ["\t\t\tqgis_code_remote", "101\tProject A\tC:/work/a.qgz\tqgis_code_remote_101"])

        out_json = io.StringIO()
        with patch.object(sys, "argv", ["qgis_remote.py", "--list", "--json"]), patch.object(
            qr, "read_instances", return_value=instances
        ), patch.object(qr, "list_pipes", return_value=live), contextlib.redirect_stdout(out_json):
            rc2 = qr.main()
        self.assertEqual(rc2, qr.EXIT_OK)
        parsed = json.loads(out_json.getvalue())
        self.assertEqual(len(parsed), 2)
        self.assertEqual(parsed[0]["pipe"], "qgis_code_remote")
        self.assertIsNone(parsed[0]["pid"])
        self.assertEqual(parsed[0]["project_path"], "")
        self.assertEqual(parsed[1]["pid"], 101)
        self.assertEqual(parsed[1]["project_title"], "Project A")
        self.assertFalse(parsed[0]["stale"])
        self.assertFalse(parsed[1]["stale"])


class CodeStampTest(unittest.TestCase):
    def test_stamp_changes_when_py_file_touched_and_skips_tests_and_pycache(self):
        import os

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "plugin.py").write_text("# plugin\n", encoding="utf-8")
            (root / "metadata.txt").write_text("[general]\nversion=1.0.0\n", encoding="utf-8")
            (root / "core").mkdir()
            core_file = root / "core" / "mod.py"
            core_file.write_text("x = 1\n", encoding="utf-8")
            (root / "tests").mkdir()
            test_file = root / "tests" / "test_mod.py"
            test_file.write_text("x = 2\n", encoding="utf-8")
            (root / "core" / "__pycache__").mkdir()
            cache_file = root / "core" / "__pycache__" / "mod.py"
            cache_file.write_text("x = 3\n", encoding="utf-8")

            base_ts = 1_700_000_000.0
            for p in (root / "plugin.py", core_file, test_file, cache_file):
                os.utime(p, (base_ts, base_ts))

            stamp1 = core_instances.compute_code_stamp(root)
            self.assertEqual(stamp1, base_ts)
            self.assertEqual(qr.compute_code_stamp(root), base_ts)

            # Touching tests/ or __pycache__/ must not change the stamp.
            os.utime(test_file, (base_ts + 100.0, base_ts + 100.0))
            os.utime(cache_file, (base_ts + 200.0, base_ts + 200.0))
            self.assertEqual(core_instances.compute_code_stamp(root), base_ts)
            self.assertEqual(qr.compute_code_stamp(root), base_ts)

            # Touching a runtime .py file updates the stamp.
            os.utime(core_file, (base_ts + 10.0, base_ts + 10.0))
            stamp2 = core_instances.compute_code_stamp(root)
            self.assertEqual(stamp2, base_ts + 10.0)
            self.assertEqual(qr.compute_code_stamp(root), base_ts + 10.0)

    def test_client_compute_code_stamp_returns_none_outside_plugin_dir(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "plugin.py").write_text("# only plugin\n", encoding="utf-8")
            self.assertIsNone(qr.compute_code_stamp(root))

    def test_write_and_read_preserves_code_stamp(self):
        with tempfile.TemporaryDirectory() as tmp:
            core_instances.write_instance(
                321, "qgis_code_remote_321", directory=tmp, code_stamp=1_700_000_123.5
            )
            core_entries = core_instances.read_instances(directory=tmp)
            client_entries = qr.read_instances(directory=tmp)
            self.assertEqual(core_entries, client_entries)
            self.assertEqual(core_entries[0]["code_stamp"], 1_700_000_123.5)


if __name__ == "__main__":
    unittest.main()
