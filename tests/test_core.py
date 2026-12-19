"""Pure-Python unit tests for QGIS_code safety and preflight checks."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from qgis_code.core.safety import (  # noqa: E402
    check_hidden_chars,
    classify_code_risk,
    classify_mutation_risk,
    classify_security_risk,
    enrich_traceback,
    preflight_check,
    preflight_warnings,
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
        self.assertEqual(classify_code_risk("import io\nio.open('a.txt', 'r').read()"), "")
        self.assertEqual(classify_code_risk("Path('a.txt').open().read()"), "")

    def test_preflight_allows_mapLayersByName_when_layer_added(self):
        for code in (
            "project.addMapLayer(lyr)\nproject.mapLayersByName('new_lyr')[0]",
            "processing.run('native:buffer', {})\nproject.mapLayersByName('Buffered')[0]",
            "processing.runAndLoadResults('native:buffer', {})\nproject.mapLayersByName('Buffered')[0]",
            "v = QgsVectorLayer('Point', 'tmp', 'memory')\nproject.addMapLayer(v)\nproject.mapLayersByName('tmp')[0]",
        ):
            with self.subTest(code=code):
                self.assertEqual(preflight_check(code, known_layers=["roads"]), "")
                self.assertTrue(preflight_warnings(code, known_layers=["roads"]))

        # Still catches QgsSpatialIndex([...]) even when addMapLayer is present.
        err = preflight_check("project.addMapLayer(lyr)\nQgsSpatialIndex([feat])", known_layers=["roads"])
        self.assertIn("QgsSpatialIndex", err)

    def test_security_vs_mutation_risk_separation(self):
        # Plain layer styling & native processing are mutation risks, NOT security risks.
        for code in (
            "layer.setRenderer(renderer)",
            "layer.setLabeling(labeling)",
            "layer.setSubsetString('id > 0')",
            "project.addMapLayer(lyr)",
            "project.addMapLayers([lyr])",
            "layout.removeLayoutItem(item)",
            "project.write('out.qgz')",
            "project.setFileName('out.qgz')",
            "layer.deleteFeature(1)",
            "layer.startEditing()",
            "processing.run('native:buffer', {'INPUT': 'a'})",
        ):
            with self.subTest(code=code):
                self.assertEqual(classify_security_risk(code), "")
                self.assertTrue(classify_mutation_risk(code))
                self.assertTrue(classify_code_risk(code))

    def test_classify_code_risk_bypasses_fixed(self):
        security_bypasses = (
            "import os\nf = os.system\nf('dir')",
            "from os import *\nsystem('dir')",
            "builtins.eval('1+1')",
            "import builtins\nbuiltins.exec('x=1')",
            "import runpy",
            "import os\nos.execvp('cmd', ['cmd'])",
            "import os\nos.spawnl(0, 'cmd')",
            "import os\nos.fork()",
            "import os\nos.kill(1, 9)",
            "import io\nio.open('out.txt', 'w')",
            "Path('out.txt').open('w')",
            "open('out.txt', mode_var)",
            "open('out.txt', mode=mode_var)",
            "import os as o\ndef f():\n    import math as o\no.system('dir')",
        )
        for code in security_bypasses:
            with self.subTest(code=code):
                self.assertTrue(classify_security_risk(code), f"Expected security risk for: {code}")
                self.assertTrue(classify_code_risk(code), f"Expected code risk for: {code}")

        # Dotted qgis.processing.run
        dotted_proc = "import qgis\nqgis.processing.run('native:buffer', {})"
        self.assertEqual(classify_security_risk(dotted_proc), "")
        self.assertTrue(classify_mutation_risk(dotted_proc))
        self.assertTrue(classify_code_risk(dotted_proc))


if __name__ == "__main__":
    unittest.main()
