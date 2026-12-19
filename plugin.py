"""QGIS plugin entry point for QGIS_code."""
from pathlib import Path

from qgis.core import QgsApplication, QgsProcessingUtils
from qgis.PyQt.QtCore import QSettings
from qgis.PyQt.QtWidgets import QAction, QLabel, QMessageBox

from .core.knowledge import Knowledge, default_knowledge_dir
from .core.processing_provider import QgisCodeProcessingProvider
from .core.remote import RemoteServer
from .core.runtime import QgisRuntime

REMOTE_SETTING = "qgis_code/external_control"


def _latest_snapshot():
    temp_dir = Path(QgsProcessingUtils.tempFolder())
    snaps = list(temp_dir.glob("qgis_code_snap_*.qgz"))
    if not snaps:
        return None
    return str(max(snaps, key=lambda p: p.stat().st_mtime))


class QgisCodePlugin:
    def __init__(self, iface):
        self.iface = iface
        self.provider = None
        self.runtime = None
        self.remote = None
        self.remote_action = None
        self.restore_action = None
        self.status_label = None

    def initGui(self):
        provider = QgisCodeProcessingProvider()
        if QgsApplication.processingRegistry().addProvider(provider):
            self.provider = provider
        self.remote_action = QAction("Allow external control", self.iface.mainWindow())
        self.remote_action.setCheckable(True)
        self.remote_action.setToolTip(
            "Let programs running as you (for example Claude Code) run Python in this QGIS window"
        )
        self.iface.addPluginToMenu("QGIS_code", self.remote_action)

        self.restore_action = QAction("Restore last snapshot", self.iface.mainWindow())
        self.restore_action.setToolTip("Restore the project from the most recent automatic snapshot")
        self.restore_action.triggered.connect(self.restore_last_snapshot)
        self.iface.addPluginToMenu("QGIS_code", self.restore_action)

        self.status_label = QLabel("QGIS_code: OFF", self.iface.mainWindow())
        bar = self.iface.statusBar()
        if bar is not None:
            bar.addPermanentWidget(self.status_label)

        if QSettings().value(REMOTE_SETTING, False, type=bool):
            self.remote_action.setChecked(True)  # already confirmed when it was turned on
            self.set_external_control(True)
        self.remote_action.toggled.connect(self._on_remote_toggled)

    def _create_runtime(self):
        data_dir = default_knowledge_dir()
        return QgisRuntime(self.iface, knowledge=Knowledge(data_dir), layer_dir=data_dir / "layers")

    def restore_last_snapshot(self):
        path = _latest_snapshot()
        if not path:
            self.iface.messageBar().pushMessage("QGIS_code", "No snapshot available to restore.")
            return
        runtime = self.runtime or self._create_runtime()
        _ok, msg = runtime.restore_snapshot(path)
        self.iface.messageBar().pushMessage("QGIS_code", msg)

    def _on_remote_toggled(self, enabled):
        if enabled:
            answer = QMessageBox.warning(
                self.iface.mainWindow(),
                "Allow external control",
                "Any program running as you will be able to run Python in this QGIS window "
                "without asking. This stays on after restart. Turn it on?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                self.remote_action.setChecked(False)
                return
        self.set_external_control(enabled)

    def set_external_control(self, enabled):
        QSettings().setValue(REMOTE_SETTING, enabled)
        if enabled:
            self._start_remote()
        else:
            self._stop_remote()
        self._update_status()

    def _start_remote(self):
        self.runtime = self._create_runtime()
        remote = RemoteServer(self.runtime)
        if remote.start():
            self.remote = remote
            self.iface.messageBar().pushMessage("QGIS_code", "External control is on.")
        else:
            self.iface.messageBar().pushMessage(
                "QGIS_code", "External control could not start. Is another QGIS window using it?"
            )

    def _stop_remote(self):
        if self.remote is not None:
            self.remote.stop()
            self.remote = None

    def _update_status(self):
        if self.status_label is not None:
            self.status_label.setText("QGIS_code: ON" if self.remote is not None else "QGIS_code: OFF")

    def unload(self):
        self._stop_remote()  # the setting is kept, so it comes back after a reload
        if self.status_label is not None:
            bar = self.iface.statusBar()
            if bar is not None:
                bar.removeWidget(self.status_label)
            self.status_label.deleteLater()
            self.status_label = None
        for attr in ("remote_action", "restore_action"):
            action = getattr(self, attr)
            if action is not None:
                self.iface.removePluginMenu("QGIS_code", action)
                action.deleteLater()
                setattr(self, attr, None)
        if self.provider is not None:
            QgsApplication.processingRegistry().removeProvider(self.provider)
            self.provider = None
