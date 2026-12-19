"""Offscreen smoke tests for the minimal QGIS_code plugin UI. Skipped when QGIS is unavailable."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

_QGIS_PREFIX = os.environ.get("QGIS_PREFIX_PATH", r"C:\Program Files\QGIS 3.44.15\apps\qgis-ltr")
_PLUGINS = os.path.join(_QGIS_PREFIX, "python", "plugins")
if os.path.isdir(_PLUGINS) and _PLUGINS not in sys.path:
    sys.path.append(_PLUGINS)
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from qgis.core import QgsApplication
    from qgis.PyQt.QtCore import QCoreApplication, QSettings
    from qgis.PyQt.QtWidgets import QMainWindow

    HAS_QGIS = True
except ImportError:  # pure Python environment
    HAS_QGIS = False


@unittest.skipUnless(HAS_QGIS, "QGIS Python bindings are not available")
class PluginSmokeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qgs = QgsApplication.instance()
        if cls.qgs is None:
            cls.qgs = QgsApplication([], True)
            cls.qgs.initQgis()
        cls.settings_dir = tempfile.TemporaryDirectory()
        QCoreApplication.setOrganizationName("qgis_code_test")
        QCoreApplication.setApplicationName("ui_smoke")
        QSettings.setDefaultFormat(QSettings.Format.IniFormat)
        QSettings.setPath(QSettings.Format.IniFormat, QSettings.Scope.UserScope, cls.settings_dir.name)
        cls.window = QMainWindow()

    @classmethod
    def tearDownClass(cls):
        cls.settings_dir.cleanup()

    def setUp(self):
        QSettings().clear()
        self.iface = MagicMock()
        self.iface.mainWindow.return_value = self.window
        self.iface.statusBar.return_value = self.window.statusBar()
        registry = QgsApplication.processingRegistry()
        stale = registry.providerById("qgis_code")  # other tests may leave one registered
        if stale is not None:
            registry.removeProvider(stale)

    def test_init_and_unload_register_menu_status_and_provider(self):
        from qgis_code.plugin import QgisCodePlugin

        plugin = QgisCodePlugin(self.iface)
        plugin.initGui()
        try:
            self.assertIsNotNone(plugin.remote_action)
            self.assertIsNotNone(plugin.restore_action)
            self.assertEqual(plugin.status_label.text(), "QGIS_code: OFF")
            self.assertIsNotNone(plugin.provider)
            self.assertEqual(self.iface.addPluginToMenu.call_count, 2)
        finally:
            plugin.unload()
        self.assertIsNone(plugin.remote_action)
        self.assertIsNone(plugin.restore_action)
        self.assertIsNone(plugin.status_label)
        self.assertIsNone(plugin.provider)

    def test_external_control_updates_status_label(self):
        from qgis_code.plugin import QgisCodePlugin

        plugin = QgisCodePlugin(self.iface)
        plugin.initGui()
        try:
            with patch("qgis_code.plugin.RemoteServer") as mock_server_cls:
                mock_server = mock_server_cls.return_value
                mock_server.start.return_value = True
                plugin.set_external_control(True)
                self.assertEqual(plugin.status_label.text(), "QGIS_code: ON")
                plugin.set_external_control(False)
                self.assertEqual(plugin.status_label.text(), "QGIS_code: OFF")
        finally:
            plugin.unload()

    def test_restore_last_snapshot_reports_when_missing(self):
        from qgis_code.plugin import QgisCodePlugin

        plugin = QgisCodePlugin(self.iface)
        plugin.initGui()
        try:
            with patch("qgis_code.plugin._latest_snapshot", return_value=None):
                plugin.restore_last_snapshot()
            self.iface.messageBar().pushMessage.assert_called_with(
                "QGIS_code", "No snapshot available to restore."
            )
        finally:
            plugin.unload()


if __name__ == "__main__":
    unittest.main()
