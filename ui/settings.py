"""Settings dialog for QGIS_code (General + Antigravity + Claude Code + Codex)."""
from qgis.PyQt.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..core.providers import PROVIDERS
from ..core.session import delete_api_key, has_api_key, save_api_key


class SettingsDialog(QDialog):
    def __init__(self, options, parent=None):
        super().__init__(parent)
        self.setWindowTitle("QGIS_code Settings")
        self.resize(620, 440)
        layout = QVBoxLayout(self)
        tabs = QTabWidget()
        layout.addWidget(tabs)

        # General tab
        general = QWidget()
        gen_layout = QVBoxLayout(general)
        gen_layout.addWidget(QLabel("Custom system instructions (applied to all providers):"))
        self.custom_prompt = QPlainTextEdit(options.get("custom_prompt", ""))
        self.custom_prompt.setPlaceholderText("e.g. Always reply in Japanese. Save outputs as GeoPackage.")
        gen_layout.addWidget(self.custom_prompt)
        timeout_row = QHBoxLayout()
        timeout_row.addWidget(QLabel("Code execution timeout (seconds, 0 = off):"))
        self.exec_timeout = QSpinBox()
        self.exec_timeout.setRange(0, 86400)
        self.exec_timeout.setValue(int(options.get("exec_timeout", 120)))
        timeout_row.addWidget(self.exec_timeout)
        timeout_row.addStretch()
        gen_layout.addLayout(timeout_row)
        tabs.addTab(general, "General")

        # Per-provider tabs
        self.exec_edits = {}
        self.auth_combos = {}
        self.key_edits = {}
        self.web_checks = {}

        for pid, spec in PROVIDERS.items():
            page = QWidget()
            form = QFormLayout(page)

            exe_edit = QLineEdit(options.get(f"{pid}_executable", spec.binary))
            browse_btn = QPushButton("Browse…")
            browse_btn.clicked.connect(lambda _=False, p=pid, e=exe_edit: self._browse(p, e))
            exe_row = QHBoxLayout()
            exe_row.addWidget(exe_edit)
            exe_row.addWidget(browse_btn)
            form.addRow("Executable", exe_row)
            self.exec_edits[pid] = exe_edit

            auth_combo = QComboBox()
            auth_combo.addItem("CLI sign-in (default)", "cli")
            auth_combo.addItem(f"API key ({spec.api_key_env})", "api_key")
            auth_combo.setCurrentIndex(max(0, auth_combo.findData(options.get(f"{pid}_auth", "cli"))))
            form.addRow("Authentication", auth_combo)
            self.auth_combos[pid] = auth_combo

            key_edit = QLineEdit()
            key_edit.setEchoMode(QLineEdit.EchoMode.Password)
            key_edit.setPlaceholderText("Saved. Enter new key to replace." if has_api_key(pid) else "Optional API key")
            del_btn = QPushButton("Delete")
            del_btn.setEnabled(has_api_key(pid))
            del_btn.clicked.connect(lambda _=False, p=pid, k=key_edit, d=del_btn: self._delete_key(p, k, d))
            key_row = QHBoxLayout()
            key_row.addWidget(key_edit)
            key_row.addWidget(del_btn)
            form.addRow("API key", key_row)
            self.key_edits[pid] = key_edit

            web_chk = QCheckBox("Allow web search")
            web_chk.setChecked(bool(options.get(f"{pid}_web_search", False)))
            if pid == "antigravity":
                web_chk.setEnabled(False)
                web_chk.setToolTip("Controlled by Antigravity CLI settings")
            form.addRow("", web_chk)
            self.web_checks[pid] = web_chk

            tabs.addTab(page, spec.label)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _browse(self, pid, edit):
        path, _ = QFileDialog.getOpenFileName(self, f"Select {PROVIDERS[pid].label} executable")
        if path:
            edit.setText(path)

    def _delete_key(self, pid, key_edit, del_btn):
        if delete_api_key(pid):
            key_edit.clear()
            key_edit.setPlaceholderText("Optional API key")
            del_btn.setEnabled(False)

    def _on_accept(self):
        for pid, key_edit in self.key_edits.items():
            val = key_edit.text().strip()
            if val and not save_api_key(pid, val):
                QMessageBox.warning(self, "API key", f"Failed to save API key for {PROVIDERS[pid].label}.")
                return
        self.accept()

    def values(self):
        out = {
            "custom_prompt": self.custom_prompt.toPlainText().strip(),
            "exec_timeout": self.exec_timeout.value(),
        }
        for pid in PROVIDERS:
            out[f"{pid}_executable"] = self.exec_edits[pid].text().strip()
            out[f"{pid}_auth"] = self.auth_combos[pid].currentData()
            out[f"{pid}_web_search"] = self.web_checks[pid].isChecked()
        return out
