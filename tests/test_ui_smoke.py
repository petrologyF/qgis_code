"""Offscreen smoke tests for the dock and settings dialog. Skipped when QGIS is unavailable."""
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

_QGIS_PREFIX = os.environ.get("QGIS_PREFIX_PATH", r"C:\Program Files\QGIS 3.44.15\apps\qgis-ltr")
_PLUGINS = os.path.join(_QGIS_PREFIX, "python", "plugins")
if os.path.isdir(_PLUGINS) and _PLUGINS not in sys.path:
    sys.path.append(_PLUGINS)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from qgis.core import QgsApplication
    from qgis.PyQt.QtWidgets import QMainWindow

    HAS_QGIS = True
except ImportError:  # pure Python environment
    HAS_QGIS = False

from qgis_code.core.providers import PROVIDERS, missing_cli_message  # noqa: E402


class MissingCliMessageTest(unittest.TestCase):
    def test_message_names_binary_install_and_settings(self):
        for pid, spec in PROVIDERS.items():
            text = missing_cli_message(pid, "No such file")
            self.assertIn(spec.binary, text)
            self.assertIn("Settings", text)
            self.assertIn("No such file", text)
            self.assertIn(spec.install_hint, text)

    def test_every_provider_has_an_install_hint(self):
        self.assertTrue(all(spec.install_hint for spec in PROVIDERS.values()))


@unittest.skipUnless(HAS_QGIS, "QGIS Python bindings are not available")
class UiSmokeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # One QgsApplication per process: re-initialising after exitQgis() crashes.
        cls.qgs = QgsApplication.instance()
        if cls.qgs is None:
            cls.qgs = QgsApplication([], True)
            cls.qgs.initQgis()
        cls.window = QMainWindow()

    def test_settings_dialog_round_trips_values(self):
        from qgis_code.ui.settings import SettingsDialog

        options = {"custom_prompt": "Reply in Japanese.", "claude_executable": "claude", "claude_auth": "cli"}
        dlg = SettingsDialog(options, self.window)
        values = dlg.values()
        self.assertEqual(values["custom_prompt"], "Reply in Japanese.")
        for pid in PROVIDERS:
            self.assertIn(f"{pid}_executable", values)
            self.assertIn(f"{pid}_auth", values)

    def test_view_follows_new_and_streaming_messages(self):
        from qgis.PyQt.QtCore import QCoreApplication, Qt
        from qgis_code.ui.dock import QgisCodeDock

        iface = MagicMock()
        iface.mainWindow.return_value = self.window
        dock = QgisCodeDock(iface)

        def settle():
            dock._flush_updates()
            for _ in range(10):
                QCoreApplication.processEvents()

        def add(role, text):
            dock._on_message_added({"role": role, "text": text})
            settle()

        try:
            dock.setWindowFlags(Qt.WindowType.Window)
            dock.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
            dock.resize(380, 500)
            dock.show()
            bar = dock.scroll.verticalScrollBar()
            long_text = "\n\n".join(["A paragraph of the reply."] * 40)
            add("You", "hello")
            add("Claude Code", long_text)
            self.assertGreater(bar.maximum(), 0)
            self.assertEqual(bar.value(), bar.maximum())
            dock._on_message_updated(len(dock.cards) - 1, {"text": long_text * 2})
            settle()
            self.assertEqual(bar.value(), bar.maximum())
            bar.setValue(0)  # the user scrolls up: streaming must not pull the view back
            dock._on_message_updated(len(dock.cards) - 1, {"text": long_text * 3})
            settle()
            self.assertEqual(bar.value(), 0)
            add("You", "next question")  # sending jumps to the latest message
            self.assertEqual(bar.value(), bar.maximum())
            self.assertFalse(dock.send_btn.icon().isNull())
        finally:
            dock.shutdown()
            dock.deleteLater()

    def test_dock_builds_with_english_starter(self):
        from qgis_code.ui.dock import QgisCodeDock

        iface = MagicMock()
        iface.mainWindow.return_value = self.window
        dock = QgisCodeDock(iface)
        try:
            self.assertEqual(dock.provider_combo.count(), len(PROVIDERS))
            self.assertIsNotNone(dock.starter_card)
            labels = [w.text() for w in dock.starter_card.findChildren(type(dock.send_btn)) if w.text()]
            self.assertTrue(labels)
            self.assertTrue(all(label.isascii() for label in labels), labels)
        finally:
            dock.shutdown()
            dock.deleteLater()


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(HAS_QGIS, "QGIS Python bindings are not available")
class MentionCompletionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qgs = QgsApplication.instance()
        if cls.qgs is None:
            cls.qgs = QgsApplication([], True)
            cls.qgs.initQgis()

    def test_completion_filters_and_inserts(self):
        from qgis_code.ui.dock import ChatInput

        box = ChatInput()
        box.candidates_provider = lambda: ["Rivers", "land use", "Roads"]
        box.show()
        box.setPlainText("clip @riv")
        box.moveCursor(box.textCursor().MoveOperation.End)
        box._update_completion()
        self.assertEqual(box._completer.completionCount(), 1)
        box._insert_completion("land use")
        self.assertEqual(box.toPlainText(), 'clip @"land use" ')
        box.setPlainText("go @")
        box.moveCursor(box.textCursor().MoveOperation.End)
        box._update_completion()
        self.assertEqual(box._completer.completionCount(), 5)  # point, area + 3 layers
        picked = []
        box.pick_requested.connect(picked.append)
        box._insert_completion("point")
        self.assertEqual(picked, ["point"])
        self.assertEqual(box.toPlainText(), "go ")
        box.close()
