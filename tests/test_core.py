"""Pure-Python unit tests for QGIS_code core protocol, providers, and store."""
import os
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from qgis_code.core.protocol import (  # noqa: E402
    AntigravityStream,
    ClaudeStream,
    CodexStream,
    InvalidResponse,
    make_stream,
    parse_response,
)
from qgis_code.core.providers import PROVIDERS, build_cli_invocation, resolve_command  # noqa: E402
from qgis_code.core.safety import (  # noqa: E402
    check_hidden_chars,
    classify_code_risk,
    enrich_traceback,
    preflight_check,
    scrub_secrets,
)
from qgis_code.core.store import SessionStore  # noqa: E402


class TestProtocolAndProviders(unittest.TestCase):
    def test_providers_registered(self):
        self.assertEqual(set(PROVIDERS), {"antigravity", "claude", "codex"})

    def test_antigravity_invocation_and_stream(self):
        args, stdin = build_cli_invocation("antigravity", "hello", model="gemini-4-hydrogen-medium", effort="high")
        self.assertIn("--output-format", args)
        self.assertIn("--input-format", args)
        self.assertIn("--json-schema", args)
        payload = json.loads(stdin.decode("utf-8"))
        self.assertEqual(payload["event"], "user")

        stream = make_stream("antigravity")
        self.assertIsInstance(stream, AntigravityStream)
        stream.feed(
            (
                json.dumps({"event": "init", "conversation_id": "conv-1"}) + "\n"
                + json.dumps({
                    "event": "step_update",
                    "step_update": {"step_type": "agent_response", "text_delta": "hi"},
                }) + "\n"
                + json.dumps({
                    "event": "result",
                    "result": {
                        "conversation_id": "conv-1",
                        "status": "SUCCESS",
                        "response": "hi",
                        "structured_output": {
                            "message": "Done",
                            "title": "Test",
                            "action": {"kind": "finish", "suggestion": ""},
                        },
                        "usage": {"input_tokens": 100, "cache_read_tokens": 50},
                    },
                }) + "\n"
            ).encode("utf-8"),
            final=True,
        )
        self.assertEqual(stream.session_id, "conv-1")
        self.assertEqual(stream.context_usage, {"tokens": 150})
        parsed = parse_response(stream.result)
        self.assertEqual(parsed["kind"], "finish")
        self.assertEqual(parsed["message"], "Done")

    def test_claude_stream_and_run_action(self):
        stream = make_stream("claude")
        self.assertIsInstance(stream, ClaudeStream)
        stream.feed(
            (
                json.dumps({"type": "system", "subtype": "init", "session_id": "cl-1"}) + "\n"
                + json.dumps({
                    "type": "result",
                    "subtype": "success",
                    "session_id": "cl-1",
                    "structured_output": {
                        "message": "Running",
                        "title": "",
                        "action": {"kind": "run", "code": "print(1)", "risk": ""},
                    },
                }) + "\n"
            ).encode("utf-8"),
            final=True,
        )
        parsed = parse_response(stream.result)
        self.assertEqual(parsed["kind"], "run")
        self.assertEqual(parsed["code"], "print(1)")

    def test_codex_stream_and_invalid_response(self):
        stream = make_stream("codex")
        self.assertIsInstance(stream, CodexStream)
        with tempfile.TemporaryDirectory() as tmp:
            args, stdin = build_cli_invocation("codex", "hi", workdir=tmp)
            self.assertIn("--output-schema", args)
            self.assertEqual(stdin, b"hi")
        with self.assertRaises(InvalidResponse):
            parse_response({"result": "not json"})

    def test_session_store_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = SessionStore(Path(tmp) / "s.sqlite3")
            sid = store.save(None, "[Antigravity] Test", {"history": [{"role": "user", "text": "hi"}]})
            self.assertTrue(store.exists(sid))
            self.assertEqual(store.load(sid)["history"][0]["text"], "hi")
            store.close()


class TestSafetyAndPreflight(unittest.TestCase):
    def test_hidden_chars_detection(self):
        self.assertEqual(check_hidden_chars("print('ok')\n\t"), "")
        self.assertIn("U+202E", check_hidden_chars("x = '\u202e'"))

    def test_preflight_checks_layer_and_spatial_index(self):
        err = preflight_check("lyr = project.mapLayersByName('raods')[0]", known_layers=["roads", "rivers"])
        self.assertIn("roads", err)
        self.assertEqual(preflight_check("lyr = project.mapLayersByName('roads')[0]", known_layers=["roads"]), "")
        idx_err = preflight_check("idx = QgsSpatialIndex([feat1, feat2])")
        self.assertIn("QgsSpatialIndex", idx_err)

    def test_classify_code_risk(self):
        self.assertEqual(classify_code_risk("print(project.crs().authid())"), "")
        self.assertIn("removeMapLayer", classify_code_risk("project.removeMapLayer(lid)"))
        self.assertIn("open()", classify_code_risk("open('out.txt', 'w').write('x')"))
        self.assertIn("subprocess", classify_code_risk("import subprocess\nsubprocess.run(['ls'])"))

    def test_scrub_secrets_and_enrich_traceback(self):
        raw = "token=sk-abcdefghijklmnop1234 url=postgres://user:s3cr3t@localhost/db Bearer abc.def.ghi"
        cleaned = scrub_secrets(raw)
        self.assertNotIn("sk-abcdefghijklmnop1234", cleaned)
        self.assertNotIn("s3cr3t", cleaned)
        self.assertNotIn("abc.def.ghi", cleaned)

        class DummyQt:
            class QgsVectorLayer:
                setName = None

        tb = (
            'Traceback (most recent call last):\n'
            '  File "runtime.py", line 10, in execute\n'
            '  File "<qgis_code>", line 1, in <module>\n'
            "AttributeError: type object 'QgsVectorLayer' has no attribute 'setNmae'"
        )
        enriched = enrich_traceback(tb, AttributeError("type object 'QgsVectorLayer' has no attribute 'setNmae'"), (DummyQt,))
        self.assertNotIn("runtime.py", enriched)
        self.assertIn("setName", enriched)
        self.assertIn("scoped enums", enriched)

    def test_classify_code_risk_extended_patterns(self):
        self.assertIn("eval()", classify_code_risk("eval('1+1')"))
        self.assertIn("getattr()", classify_code_risk("getattr(obj, 'x')"))
        self.assertIn("requests", classify_code_risk("import requests"))
        self.assertIn("urllib.request", classify_code_risk("from urllib.request import urlopen"))
        self.assertIn("write_text()", classify_code_risk("Path('a.txt').write_text('hi')"))
        self.assertIn("write_bytes()", classify_code_risk("p.write_bytes(b'hi')"))
        self.assertIn("unlink()", classify_code_risk("p.unlink()"))

    def test_classify_code_risk_aliases_and_from_imports(self):
        # bare calls after "from os import ...", aliased modules, and native-code imports.
        self.assertTrue(classify_code_risk("from os import system\nsystem('dir')"))
        self.assertTrue(classify_code_risk("from subprocess import run as r\nr(['ls'])"))
        self.assertIn("os.system()", classify_code_risk("import os as o\no.system('dir')"))
        for module in ("ctypes", "importlib", "multiprocessing", "pickle", "smtplib"):
            self.assertIn(module, classify_code_risk(f"import {module}"))
        self.assertTrue(classify_code_risk("from importlib import import_module"))

    def test_classify_code_risk_keeps_read_only_code_safe(self):
        self.assertEqual(classify_code_risk("import os\nprint(os.path.join('a', 'b'))"), "")
        self.assertEqual(classify_code_risk("from os import path\nprint(path.exists('a'))"), "")
        self.assertEqual(classify_code_risk("from os.path import join\njoin('a', 'b')"), "")

    def test_parse_response_markdown_fence_fallback(self):
        fenced = (
            "Here is the JSON:\n```json\n"
            + json.dumps({
                "message": "Ready",
                "title": "",
                "action": {"kind": "finish", "suggestion": ""},
            })
            + "\n```\n"
        )
        parsed = parse_response({"result": fenced})
        self.assertEqual(parsed["kind"], "finish")
        self.assertEqual(parsed["message"], "Ready")

    def test_streaming_partial_message_extraction(self):
        stream = make_stream("antigravity")
        p1 = stream.feed((json.dumps({"event": "step_update", "step_update": {"step_type": "agent_response", "text_delta": '{"mess'}}) + "\n").encode("utf-8"))
        self.assertEqual(p1["message"], "")
        p2 = stream.feed((json.dumps({"event": "step_update", "step_update": {"step_type": "agent_response", "text_delta": 'age": "Hello\\n"World'}}) + "\n").encode("utf-8"))
        self.assertEqual(p2["message"], 'Hello\n')

        cstream = make_stream("claude")
        cp = cstream.feed((json.dumps({
            "type": "stream_event",
            "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": '{"message": "Hi there'}},
        }) + "\n").encode("utf-8"))
        self.assertEqual(cp["message"], "Hi there")

    @unittest.skipUnless(os.name == "nt", "Windows paths cannot be built on other systems")
    def test_resolve_command_windows_cmd_and_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cmd_path = root / "claude.cmd"
            cmd_path.write_text("@echo off\n", encoding="utf-8")
            entry = root / "node_modules" / "@anthropic-ai" / "claude-code" / "cli.js"
            entry.parent.mkdir(parents=True)
            entry.write_text("console.log('ok');\n", encoding="utf-8")

            with patch("qgis_code.core.providers.os.name", "nt"), \
                 patch("qgis_code.core.providers.resolve_executable", return_value=str(cmd_path)), \
                 patch("qgis_code.core.providers.shutil.which", return_value=r"C:\Program Files\nodejs\node.exe"):
                exe, prefix = resolve_command("claude")
                self.assertEqual(exe, r"C:\Program Files\nodejs\node.exe")
                self.assertEqual(prefix, [str(entry)])

            with patch("qgis_code.core.providers.os.name", "nt"), \
                 patch("qgis_code.core.providers.resolve_executable", return_value=str(cmd_path)), \
                 patch("qgis_code.core.providers.shutil.which", return_value=None):
                exe, prefix = resolve_command("claude")
                self.assertEqual(exe, str(cmd_path))
                self.assertEqual(prefix, [])


if __name__ == "__main__":
    unittest.main()
