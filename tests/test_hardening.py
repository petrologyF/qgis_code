"""Security defaults for the public release."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from qgis_code.core.providers import build_cli_invocation
from qgis_code.core.safety import classify_code_risk, scrub_secrets

try:
    from qgis.core import QgsApplication

    HAS_QGIS = True
except ImportError:
    HAS_QGIS = False


class AntigravityDenyTest(unittest.TestCase):
    def test_own_tools_are_denied_for_the_session(self):
        args, _ = build_cli_invocation("antigravity", "hi")
        deny = json.loads(args[args.index("--settings") + 1])["permissions"]["deny"]
        for action in ("write_file", "read_file", "command", "unsandboxed", "read_url", "execute_url", "mcp"):
            self.assertIn(f"{action}(*)", deny)
        self.assertNotIn("--dangerously-skip-permissions", args)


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


@unittest.skipUnless(HAS_QGIS, "QGIS Python bindings are not available")
class QgisDefaultsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from qgis.PyQt.QtCore import QCoreApplication, QSettings

        cls.app = QgsApplication.instance() or QgsApplication([], True)
        cls.app.initQgis()
        cls.settings_dir = tempfile.TemporaryDirectory()
        QCoreApplication.setOrganizationName("qgis_code_test")
        QCoreApplication.setApplicationName("hardening")
        QSettings.setDefaultFormat(QSettings.Format.IniFormat)
        QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, cls.settings_dir.name)

    @classmethod
    def tearDownClass(cls):
        cls.settings_dir.cleanup()

    def test_new_install_asks_before_running(self):
        from qgis.PyQt.QtCore import QSettings

        from qgis_code.core.session import ChatSession

        QSettings().clear()
        with tempfile.TemporaryDirectory() as tmp:
            session = ChatSession(session_path=Path(tmp) / "s.sqlite3")
            self.assertEqual(session.options["approval_mode"], "ask")
            session.shutdown()

    def test_messages_do_not_load_files(self):
        from qgis.PyQt.QtCore import QUrl
        from qgis.PyQt.QtGui import QColor, QImage, QTextDocument

        from qgis_code.ui.dock import MarkdownView

        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "secret.png")
            image = QImage(40, 40, QImage.Format.Format_RGB32)
            image.fill(QColor("red"))
            image.save(path)
            url = QUrl.fromLocalFile(path)
            view = MarkdownView()
            view.set_text(f"![x]({url.toString()})")
            view.document().documentLayout().documentSize()
            loaded = view.document().resource(QTextDocument.ResourceType.ImageResource, url)
            self.assertEqual(loaded.width(), 1)

    def test_only_web_links_open(self):
        from qgis.PyQt.QtCore import QUrl

        from qgis_code.ui.dock import is_web_link

        self.assertTrue(is_web_link(QUrl("https://docs.qgis.org/")))
        for bad in ("file:///C:/Windows/System32/calc.exe", "\\\\host\\share\\a.exe", "ms-settings:", "a.exe"):
            self.assertFalse(is_web_link(QUrl(bad)), bad)


if __name__ == "__main__":
    unittest.main()
