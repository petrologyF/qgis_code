"""QGIS plugin entry point for QGIS_code."""
import os

from qgis.core import QgsApplication
from qgis.PyQt.QtCore import Qt, QSettings
from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import QAction, QMessageBox

from .core.knowledge import Knowledge
from .core.processing_provider import QgisCodeProcessingProvider
from .core.remote import RemoteServer
from .core.runtime import QgisRuntime
from .core.session import default_knowledge_dir
from .ui.dock import QgisCodeDock

ICON_PATH = os.path.join(os.path.dirname(__file__), "icons", "icon.svg")
REMOTE_SETTING = "qgis_code/external_control"


class QgisCodePlugin:
    def __init__(self, iface):
        self.iface = iface
        self.dock = None
        self.action = None
        self.provider = None
        self.remote = None
        self.remote_action = None

    def initGui(self):
        provider = QgisCodeProcessingProvider()
        if QgsApplication.processingRegistry().addProvider(provider):
            self.provider = provider
        self.action = QAction(QIcon(ICON_PATH), "QGIS_code", self.iface.mainWindow())
        self.action.setToolTip("Open the QGIS_code AI agent panel")
        self.action.setMenuRole(QAction.MenuRole.NoRole)
        self.action.triggered.connect(self.show)
        self.iface.addPluginToMenu("QGIS_code", self.action)
        self.iface.addToolBarIcon(self.action)
        self.remote_action = QAction("Allow external control", self.iface.mainWindow())
        self.remote_action.setCheckable(True)
        self.remote_action.setToolTip(
            "Let programs running as you (for example Claude Code) run Python in this QGIS window"
        )
        self.iface.addPluginToMenu("QGIS_code", self.remote_action)
        if QSettings().value(REMOTE_SETTING, False, type=bool):
            self.remote_action.setChecked(True)  # already confirmed when it was turned on
            self.set_external_control(True)
        self.remote_action.toggled.connect(self._on_remote_toggled)
        if QSettings().value("qgis_code/dock_open", True, type=bool):
            self.show()

    def show(self):
        if self.dock is None:
            self.dock = QgisCodeDock(self.iface)
            self.iface.addTabifiedDockWidget(
                Qt.DockWidgetArea.RightDockWidgetArea,
                self.dock,
                ["LayerStyling", "ProcessingToolbox"],
                True,
            )
            self.dock.toggleViewAction().toggled.connect(
                lambda visible: QSettings().setValue("qgis_code/dock_open", visible)
            )
        self.dock.show()
        self.dock.raise_()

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

    def _start_remote(self):
        data_dir = default_knowledge_dir()  # share memory, skills and layer folder with the chat panel
        runtime = QgisRuntime(self.iface, knowledge=Knowledge(data_dir), layer_dir=data_dir / "layers")
        remote = RemoteServer(runtime)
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

    def unload(self):
        self._stop_remote()  # the setting is kept, so it comes back after a reload
        if self.remote_action is not None:
            self.iface.removePluginMenu("QGIS_code", self.remote_action)
            self.remote_action.deleteLater()
            self.remote_action = None
        if self.provider is not None:
            QgsApplication.processingRegistry().removeProvider(self.provider)
            self.provider = None
        if self.dock is not None:
            self.dock.shutdown()
            self.iface.removeDockWidget(self.dock)
            self.dock.deleteLater()
            self.dock = None
        if self.action is not None:
            self.iface.removePluginMenu("QGIS_code", self.action)
            self.iface.removeToolBarIcon(self.action)
            self.action.deleteLater()
            self.action = None
