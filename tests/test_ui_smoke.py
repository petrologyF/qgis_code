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
        self._reg_tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._reg_tmp.cleanup)
        reg_patch = patch("qgis_code.core.instances.registry_dir", return_value=Path(self._reg_tmp.name))
        reg_patch.start()
        self.addCleanup(reg_patch.stop)
        pipes_patch = patch("qgis_code.plugin.list_pipes", return_value=[])
        pipes_patch.start()
        self.addCleanup(pipes_patch.stop)
        # A strict mock: only the QgisInterface methods the plugin may use. A plain MagicMock
        # accepts any attribute and hid a call to the non-existent iface.statusBar().
        self.iface = MagicMock(spec=[
            "mainWindow", "addPluginToMenu", "removePluginMenu", "messageBar",
            "mapCanvas", "activeLayer", "layerTreeView",
        ])
        self.iface.mainWindow.return_value = self.window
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
            self.assertIsNotNone(plugin.safe_mode_action)
            self.assertIsNotNone(plugin.restore_action)
            self.assertIsNotNone(plugin.timeout_action)
            self.assertEqual(plugin.status_label.text(), "QGIS_code: OFF")
            self.assertIsNotNone(plugin.provider)
            self.assertEqual(self.iface.addPluginToMenu.call_count, 4)
        finally:
            plugin.unload()
        self.assertIsNone(plugin.remote_action)
        self.assertIsNone(plugin.safe_mode_action)
        self.assertIsNone(plugin.restore_action)
        self.assertIsNone(plugin.timeout_action)
        self.assertIsNone(plugin.status_label)
        self.assertIsNone(plugin.provider)

    def test_external_control_updates_status_label(self):
        from qgis_code.core.instances import read_instances
        from qgis_code.core.remote import PIPE_NAME
        from qgis_code.plugin import QgisCodePlugin

        plugin = QgisCodePlugin(self.iface)
        plugin.initGui()
        pid = os.getpid()
        expected_pipe = f"{PIPE_NAME}_{pid}"
        try:
            with patch("qgis_code.plugin.RemoteServer") as mock_server_cls:
                mock_server = mock_server_cls.return_value
                mock_server.name = expected_pipe
                mock_server.start.return_value = True
                plugin.set_external_control(True)
                self.assertEqual(mock_server_cls.call_args.kwargs["name"], expected_pipe)
                self.assertEqual(plugin.status_label.text(), f"QGIS_code: ON (pid {pid})")
                entries = read_instances(self._reg_tmp.name)
                self.assertEqual(len(entries), 1)
                self.assertEqual(entries[0]["pid"], pid)
                self.assertEqual(entries[0]["pipe"], expected_pipe)
                plugin.set_external_control(False)
                self.assertEqual(plugin.status_label.text(), "QGIS_code: OFF")
                self.assertEqual(read_instances(self._reg_tmp.name), [])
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

    def test_failed_start_unchecks_action_and_clears_setting(self):
        from qgis_code.plugin import REMOTE_SETTING, QgisCodePlugin

        plugin = QgisCodePlugin(self.iface)
        plugin.initGui()
        try:
            from qgis.PyQt.QtWidgets import QMessageBox

            with patch("qgis_code.plugin.RemoteServer") as mock_server_cls, patch.object(
                QMessageBox, "warning", return_value=QMessageBox.StandardButton.Yes
            ):
                mock_server_cls.return_value.start.return_value = False
                plugin.remote_action.setChecked(True)
                plugin.set_external_control(True)
                self.assertFalse(plugin.remote_action.isChecked())
                self.assertFalse(QSettings().value(REMOTE_SETTING, False, type=bool))
                self.assertIsNone(plugin.remote)
        finally:
            plugin.unload()

    def test_set_external_control_twice_is_idempotent_and_stop_cancels_tasks(self):
        from qgis_code.plugin import QgisCodePlugin

        plugin = QgisCodePlugin(self.iface)
        plugin.initGui()
        try:
            with patch("qgis_code.plugin.RemoteServer") as mock_server_cls:
                mock_server_cls.return_value.start.return_value = True
                plugin.set_external_control(True)
                plugin.set_external_control(True)
                self.assertEqual(mock_server_cls.call_count, 1)
                tid = plugin.runtime.tasks.start("pending")
                self.assertIn(tid, plugin.runtime.tasks.pending)
                plugin.set_external_control(False)
                self.assertEqual(plugin.runtime.tasks.pending, {})
        finally:
            plugin.unload()

    def test_declining_warning_does_not_reenter_toggle(self):
        from qgis.PyQt.QtWidgets import QMessageBox
        from qgis_code.plugin import QgisCodePlugin

        plugin = QgisCodePlugin(self.iface)
        plugin.initGui()
        try:
            with patch.object(QMessageBox, "warning", return_value=QMessageBox.StandardButton.No), patch.object(
                plugin, "set_external_control"
            ) as mock_set:
                plugin.remote_action.setChecked(True)
                mock_set.assert_not_called()
                self.assertFalse(plugin.remote_action.isChecked())
        finally:
            plugin.unload()

    def test_safe_mode_toggle_persists_setting_and_updates_remote(self):
        from qgis_code.plugin import SAFE_MODE_SETTING, QgisCodePlugin

        plugin = QgisCodePlugin(self.iface)
        plugin.initGui()
        try:
            self.assertFalse(plugin.safe_mode_action.isChecked())
            self.assertFalse(QSettings().value(SAFE_MODE_SETTING, False, type=bool))
            with patch("qgis_code.plugin.RemoteServer") as mock_server_cls:
                mock_server = mock_server_cls.return_value
                mock_server.start.return_value = True
                plugin.set_external_control(True)
                mock_server_cls.assert_called_once()
                self.assertFalse(mock_server_cls.call_args.kwargs["safe_mode"])

                plugin.safe_mode_action.setChecked(True)
                self.assertTrue(QSettings().value(SAFE_MODE_SETTING, False, type=bool))
                self.assertTrue(plugin.remote.safe_mode)

                plugin.safe_mode_action.setChecked(False)
                self.assertFalse(QSettings().value(SAFE_MODE_SETTING, False, type=bool))
                self.assertFalse(plugin.remote.safe_mode)

                plugin.safe_mode_action.setChecked(True)
        finally:
            plugin.unload()

        # Reloading restores the persisted setting.
        plugin2 = QgisCodePlugin(self.iface)
        plugin2.initGui()
        try:
            self.assertTrue(plugin2.safe_mode_action.isChecked())
        finally:
            plugin2.unload()

    def test_remote_state_updates_status_label_to_busy_and_back(self):
        from qgis_code.plugin import QgisCodePlugin

        plugin = QgisCodePlugin(self.iface)
        plugin.initGui()
        pid = os.getpid()
        try:
            with patch("qgis_code.plugin.RemoteServer") as mock_server_cls:
                mock_server_cls.return_value.start.return_value = True
                plugin.set_external_control(True)
                self.assertEqual(plugin.status_label.text(), f"QGIS_code: ON (pid {pid})")
                plugin._on_remote_state("busy")
                self.assertEqual(plugin.status_label.text(), f"QGIS_code: Busy (pid {pid})")
                plugin._on_remote_state("idle")
                self.assertEqual(plugin.status_label.text(), f"QGIS_code: ON (pid {pid})")
        finally:
            plugin.unload()

    def test_execution_timeout_setting_persists_and_updates_runtime(self):
        from qgis.PyQt.QtWidgets import QInputDialog
        from qgis_code.core.constants import DEFAULT_TIMEOUT_SEC
        from qgis_code.plugin import TIMEOUT_SETTING, QgisCodePlugin

        plugin = QgisCodePlugin(self.iface)
        plugin.initGui()
        try:
            self.assertEqual(plugin._create_runtime().timeout, DEFAULT_TIMEOUT_SEC)
            with patch("qgis_code.plugin.RemoteServer") as mock_server_cls:
                mock_server_cls.return_value.start.return_value = True
                plugin.set_external_control(True)
                self.assertEqual(plugin.runtime.timeout, DEFAULT_TIMEOUT_SEC)

                with patch.object(QInputDialog, "getInt", return_value=(45, True)):
                    plugin.timeout_action.trigger()
                self.assertEqual(QSettings().value(TIMEOUT_SETTING, type=int), 45)
                self.assertEqual(plugin.runtime.timeout, 45)

                with patch.object(QInputDialog, "getInt", return_value=(99, False)):
                    plugin.timeout_action.trigger()
                self.assertEqual(QSettings().value(TIMEOUT_SETTING, type=int), 45)
                self.assertEqual(plugin.runtime.timeout, 45)
        finally:
            plugin.unload()

        plugin2 = QgisCodePlugin(self.iface)
        plugin2.initGui()
        try:
            self.assertEqual(plugin2._create_runtime().timeout, 45)
        finally:
            plugin2.unload()


if __name__ == "__main__":
    unittest.main()
