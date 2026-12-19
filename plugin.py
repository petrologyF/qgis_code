"""QGIS plugin entry point for QGIS_code."""
import os
from datetime import datetime, timezone
from pathlib import Path

from qgis.core import QgsApplication, QgsProcessingUtils, QgsProject
from qgis.PyQt.QtCore import QSettings, QSignalBlocker
from qgis.PyQt.QtWidgets import QAction, QInputDialog, QLabel, QMessageBox

from .core.constants import DEFAULT_TIMEOUT_SEC
from .core.instances import (
    compute_code_stamp,
    list_pipes,
    prune_stale_instances,
    remove_instance,
    write_instance,
)
from .core.knowledge import Knowledge, default_knowledge_dir
from .core.processing_provider import QgisCodeProcessingProvider
from .core.remote import PIPE_NAME, RemoteServer
from .core.runtime import QgisRuntime

REMOTE_SETTING = "qgis_code/external_control"
SAFE_MODE_SETTING = "qgis_code/safe_mode"
TIMEOUT_SETTING = "qgis_code/exec_timeout"


def _latest_snapshot():
    temp_dir = Path(QgsProcessingUtils.tempFolder())
    snaps = list(temp_dir.glob("qgis_code_snap_*.qgz")) if temp_dir.is_dir() else []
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
        self.safe_mode_action = None
        self.restore_action = None
        self.timeout_action = None
        self.status_label = None
        self._project_signals_connected = False
        self._started_at = None
        self._code_stamp = compute_code_stamp()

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

        self.safe_mode_action = QAction("Safe mode (block OS and file access)", self.iface.mainWindow())
        self.safe_mode_action.setCheckable(True)
        self.safe_mode_action.setToolTip(
            "Block OS, subprocess, network, and file-writing calls from external control"
        )
        self.safe_mode_action.setChecked(QSettings().value(SAFE_MODE_SETTING, False, type=bool))
        self.safe_mode_action.toggled.connect(self._on_safe_mode_toggled)
        self.iface.addPluginToMenu("QGIS_code", self.safe_mode_action)

        self.restore_action = QAction("Restore last snapshot", self.iface.mainWindow())
        self.restore_action.setToolTip("Restore the project from the most recent automatic snapshot")
        self.restore_action.triggered.connect(self.restore_last_snapshot)
        self.iface.addPluginToMenu("QGIS_code", self.restore_action)

        self.timeout_action = QAction("Execution timeout...", self.iface.mainWindow())
        self.timeout_action.setToolTip("Set Python execution timeout in seconds (0 disables)")
        self.timeout_action.triggered.connect(self._on_timeout_triggered)
        self.iface.addPluginToMenu("QGIS_code", self.timeout_action)

        self.status_label = QLabel("QGIS_code: OFF", self.iface.mainWindow())
        bar = self._status_bar()
        if bar is not None:
            bar.addPermanentWidget(self.status_label)

        if QSettings().value(REMOTE_SETTING, False, type=bool):
            self.remote_action.setChecked(True)  # already confirmed when it was turned on
            self.set_external_control(True)
        self.remote_action.toggled.connect(self._on_remote_toggled)

    def _exec_timeout(self):
        val = QSettings().value(TIMEOUT_SETTING, DEFAULT_TIMEOUT_SEC, type=int)
        return max(0, min(3600, int(val)))

    def _on_timeout_triggered(self):
        value, ok = QInputDialog.getInt(
            self.iface.mainWindow(),
            "Execution timeout",
            "Timeout in seconds (0 disables):",
            self._exec_timeout(),
            0,
            3600,
        )
        if not ok:
            return
        QSettings().setValue(TIMEOUT_SETTING, int(value))
        if self.runtime is not None:
            self.runtime.timeout = int(value)

    def _status_bar(self):
        # QgisInterface has no statusBar(); the main window does.
        window = self.iface.mainWindow()
        return window.statusBar() if window is not None else None

    def _create_runtime(self):
        data_dir = default_knowledge_dir()
        runtime = QgisRuntime(self.iface, knowledge=Knowledge(data_dir), layer_dir=data_dir / "layers")
        runtime.timeout = self._exec_timeout()
        return runtime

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
                with QSignalBlocker(self.remote_action):
                    self.remote_action.setChecked(False)
                return
        self.set_external_control(enabled)

    def _is_safe_mode(self):
        if self.safe_mode_action is not None:
            return bool(self.safe_mode_action.isChecked())
        return bool(QSettings().value(SAFE_MODE_SETTING, False, type=bool))

    def _on_safe_mode_toggled(self, enabled):
        QSettings().setValue(SAFE_MODE_SETTING, bool(enabled))
        if self.remote is not None:
            self.remote.safe_mode = bool(enabled)

    def set_external_control(self, enabled):
        if enabled:
            started = self._start_remote()
            QSettings().setValue(REMOTE_SETTING, started)
            if not started and self.remote_action is not None:
                with QSignalBlocker(self.remote_action):
                    self.remote_action.setChecked(False)
        else:
            QSettings().setValue(REMOTE_SETTING, False)
            self._stop_remote()
        self._update_status()

    def _start_remote(self):
        if self.remote is not None:
            return True
        if self.runtime is None:
            self.runtime = self._create_runtime()
        else:
            self.runtime.timeout = self._exec_timeout()
        pid_name = f"{PIPE_NAME}_{os.getpid()}"
        remote = RemoteServer(
            self.runtime, name=pid_name, safe_mode=self._is_safe_mode(), on_state=self._on_remote_state
        )
        if not remote.start():
            self.iface.messageBar().pushMessage(
                "QGIS_code", "External control could not start."
            )
            return False
        self.remote = remote
        self._started_at = datetime.now(timezone.utc).isoformat()
        prune_stale_instances(list_pipes())
        self._refresh_registry()
        self._connect_project_signals()
        self.iface.messageBar().pushMessage(
            "QGIS_code", f"External control is on (pipe: {pid_name})."
        )
        return True

    def _refresh_registry(self, *_args):
        if self.remote is None:
            return
        proj = QgsProject.instance()
        write_instance(
            os.getpid(),
            self.remote.name,
            project_path=proj.fileName() or "",
            project_title=proj.title() or "",
            started=self._started_at,
            code_stamp=self._code_stamp,
        )

    def _connect_project_signals(self):
        if self._project_signals_connected:
            return
        proj = QgsProject.instance()
        for sig in (proj.fileNameChanged, proj.readProject, proj.cleared, proj.projectSaved):
            sig.connect(self._refresh_registry)
        self._project_signals_connected = True

    def _disconnect_project_signals(self):
        if not self._project_signals_connected:
            return
        proj = QgsProject.instance()
        for sig in (proj.fileNameChanged, proj.readProject, proj.cleared, proj.projectSaved):
            try:
                sig.disconnect(self._refresh_registry)
            except (TypeError, RuntimeError):
                pass
        self._project_signals_connected = False

    def _on_remote_state(self, state):
        if self.status_label is None:
            return
        if state == "busy":
            self.status_label.setText(f"QGIS_code: Busy (pid {os.getpid()})")
            QgsApplication.processEvents()
        else:
            self._update_status()

    def _stop_remote(self):
        self._disconnect_project_signals()
        remove_instance(os.getpid())
        self._started_at = None
        if self.remote is not None:
            self.remote.stop()
            self.remote = None
        if self.runtime is not None:
            self.runtime.tasks.cancel_all()

    def _update_status(self):
        if self.status_label is not None:
            text = f"QGIS_code: ON (pid {os.getpid()})" if self.remote is not None else "QGIS_code: OFF"
            self.status_label.setText(text)

    def unload(self):
        self._stop_remote()  # the setting is kept, so it comes back after a reload
        if self.runtime is not None:
            self.runtime.cleanup()
        if self.status_label is not None:
            bar = self._status_bar()
            if bar is not None:
                bar.removeWidget(self.status_label)
            self.status_label.deleteLater()
            self.status_label = None
        for attr in ("remote_action", "safe_mode_action", "restore_action", "timeout_action"):
            action = getattr(self, attr)
            if action is not None:
                self.iface.removePluginMenu("QGIS_code", action)
                action.deleteLater()
                setattr(self, attr, None)
        if self.provider is not None:
            QgsApplication.processingRegistry().removeProvider(self.provider)
            self.provider = None
