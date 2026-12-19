"""Pure-Python unit tests for QGIS_code safety and preflight checks."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from qgis_code.core.safety import (  # noqa: E402
    check_hidden_chars,
    classify_code_risk,
    enrich_traceback,
    preflight_check,
    scrub_secrets,
)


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


if __name__ == "__main__":
    unittest.main()
