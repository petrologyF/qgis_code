"""Security defaults for the public release."""
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from qgis_code.core.safety import classify_code_risk, scrub_secrets  # noqa: E402


class RiskTest(unittest.TestCase):
    def test_side_effects_need_confirmation(self):
        for code in (
            "processing.run('native:buffer', {'OUTPUT': 'x.gpkg'})",
            "import processing as p\np.run('qgis_code:download_file', {'URL': u})",
            "processing.runAndLoadResults('native:buffer', {})",
            "processing.run(alg_id, {})",
            "run_async('native:buffer', {})",
            "remember('always do x')",
            "save_skill('a', 'b', 'c')",
            "forget('x')",
            "from qgis.PyQt.QtCore import QProcess",
            "from qgis.PyQt.QtNetwork import QTcpSocket",
            "from qgis.core import QgsNetworkAccessManager",
            "import os\nos.startfile('a.exe')",
            "project.read('other.qgz')",
            "iface.actionSaveProject().trigger()",
        ):
            with self.subTest(code=code):
                self.assertTrue(classify_code_risk(code))

    def test_inspection_stays_automatic(self):
        for code in (
            "print(processing.run('qgis_code:project_state', {})['STATE'])",
            "print(processing.run('qgis_code:validate_layer', {'INPUT': layer('a')})['REPORT'])",
            "summary()",
            "print(open('a.txt').read())",
        ):
            with self.subTest(code=code):
                self.assertEqual(classify_code_risk(code), "")


class ScrubTest(unittest.TestCase):
    def test_unquoted_secrets_are_redacted(self):
        raw = "https://x.test/t?apikey=abc123&z=1 PG: host=h password=hunter2 dbname=d access_token=zzz"
        cleaned = scrub_secrets(raw)
        for secret in ("abc123", "hunter2", "zzz"):
            self.assertNotIn(secret, cleaned)
        self.assertIn("&z=1", cleaned)
        self.assertIn("dbname=d", cleaned)

    def test_colon_and_escaped_quote_secrets_are_redacted(self):
        raw = r"""{"api_key": "sk_test_secret", 'token': 'a\'b\'c', password='x\'y'}"""
        cleaned = scrub_secrets(raw)
        for secret in ("sk_test_secret", r"a\'b\'c", r"x\'y"):
            self.assertNotIn(secret, cleaned)
        self.assertEqual(cleaned.count("[REDACTED]"), 3)


if __name__ == "__main__":
    unittest.main()
