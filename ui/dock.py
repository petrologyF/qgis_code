"""Main QGIS dock widget for QGIS_code."""
import os
import tempfile
import threading
from math import ceil
from pathlib import Path

from qgis.core import QgsProcessingUtils,QgsProject, QgsWkbTypes
from qgis.gui import QgsMapToolEmitPoint, QgsMapToolExtent
from qgis.PyQt.QtCore import QEvent, QPoint, QRect, QSize, QStringListModel, Qt, QTimer, pyqtSignal
from qgis.PyQt.QtGui import QDesktopServices, QFontDatabase, QImage, QTextCursor, QTextOption
from qgis.PyQt.QtWidgets import (
    QAbstractButton,
    QApplication,
    QComboBox,
    QCompleter,
    QDockWidget,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTextBrowser,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..core.mentions import (
    SPECIAL_MENTIONS,
    build_context,
    current_mention_prefix,
    format_area,
    format_point,
    quote_if_needed,
)
from ..core.providers import PROVIDERS, list_models
from ..core.session import ChatSession
from .icons import line_icon
from .settings import SettingsDialog
from .theme import build_dock_stylesheet, get_palette, is_dark_theme

_STARTER_PROMPTS = (
    "Summarize this project and its layers",
    "Check the active layer's CRS and fields",
    "Buffer the selected features",
)


def _make_action_button(icon_name, tooltip, object_name="IconBtn"):
    btn = QPushButton()
    btn.setObjectName(object_name)
    btn.setToolTip(tooltip)
    btn.setAccessibleName(tooltip)
    btn.setCursor(Qt.CursorShape.PointingHandCursor)
    btn.setProperty("iconName", icon_name)
    btn.setIconSize(QSize(16, 16))
    return btn


def _tint_icons(root, dark):
    """(Re)draw every named line icon under `root` in the theme's colors."""
    palette = get_palette(dark=dark)
    for btn in root.findChildren(QAbstractButton):
        name = btn.property("iconName")
        if not name:
            continue
        if btn.objectName() == "PrimaryBtn":
            color = palette["accent_text"]
        elif btn.objectName() == "CodeActionBtn":
            color = "#e5e7eb"  # the code header is dark in both themes
        else:
            color = palette["muted"]
        btn.setIcon(line_icon(name, color))


class FlowLayout(QLayout):
    """Wrapping horizontal layout for choice pills and attachment chips."""

    def __init__(self, parent=None, spacing=6):
        super().__init__(parent)
        self._items = []
        self._spacing = spacing

    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, index):
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index):
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._do_layout(QRect(0, 0, width, 0), test_only=True)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._do_layout(rect, test_only=False)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        size = QSize()
        for item in self._items:
            size = size.expandedTo(item.minimumSize())
        m = self.contentsMargins()
        return size + QSize(m.left() + m.right(), m.top() + m.bottom())

    def _do_layout(self, rect, test_only):
        m = self.contentsMargins()
        effective = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        x, y, line_h = effective.x(), effective.y(), 0
        for item in self._items:
            hint = item.sizeHint()
            next_x = x + hint.width() + self._spacing
            if next_x - self._spacing > effective.right() and line_h > 0:
                x = effective.x()
                y += line_h + self._spacing
                next_x = x + hint.width() + self._spacing
                line_h = 0
            if not test_only:
                item.setGeometry(QRect(QPoint(x, y), hint))
            x = next_x
            line_h = max(line_h, hint.height())
        return y + line_h - rect.y() + m.bottom()


class ChatInput(QPlainTextEdit):
    """Input box supporting Enter-to-send, IME composition guard, and file/image drop."""

    submitted = pyqtSignal()
    files_attached = pyqtSignal(list)
    focus_changed = pyqtSignal(bool)
    pick_requested = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("ChatInput")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.composing = False
        self.candidates_provider = None  # callable -> list of layer names for `@` completion
        self._mention_start = -1
        self._model = QStringListModel(self)
        self._completer = QCompleter(self._model, self)
        self._completer.setWidget(self)
        self._completer.setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        self._completer.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self._completer.setFilterMode(Qt.MatchFlag.MatchContains)
        self._completer.activated[str].connect(self._insert_completion)
        self.textChanged.connect(self._update_completion)

    def _update_completion(self):
        popup = self._completer.popup()
        if self.composing or self.candidates_provider is None:
            popup.hide()
            return
        text = self.toPlainText()[: self.textCursor().position()]
        found = current_mention_prefix(text)
        if found is None:
            popup.hide()
            return
        self._mention_start, prefix = found
        self._model.setStringList(list(SPECIAL_MENTIONS) + list(self.candidates_provider()))
        self._completer.setCompletionPrefix(prefix)
        if self._completer.completionCount() == 0:
            popup.hide()
            return
        popup.setCurrentIndex(self._completer.completionModel().index(0, 0))
        rect = self.cursorRect()
        rect.setWidth(popup.sizeHintForColumn(0) + popup.verticalScrollBar().sizeHint().width())
        self._completer.complete(rect)

    def _insert_completion(self, name):
        cursor = self.textCursor()
        end = cursor.position()
        cursor.setPosition(self._mention_start)
        cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
        if name in SPECIAL_MENTIONS:
            cursor.removeSelectedText()
            self.setTextCursor(cursor)
            self.pick_requested.emit(name)
            return
        cursor.insertText(quote_if_needed(name) + " ")
        self.setTextCursor(cursor)

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.focus_changed.emit(True)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.focus_changed.emit(False)

    def canInsertFromMimeData(self, source):
        return source.hasUrls() or (source.hasImage() and not source.hasText()) or super().canInsertFromMimeData(source)

    def insertFromMimeData(self, source):
        if source.hasUrls():
            paths = [u.toLocalFile() for u in source.urls() if u.isLocalFile()]
            if paths:
                self.files_attached.emit(paths)
                return
        if source.hasImage() and not source.hasText():
            fd, path = tempfile.mkstemp(prefix="qgis_code_paste_", suffix=".png", dir=QgsProcessingUtils.tempFolder())
            os.close(fd)
            if source.imageData().save(path, "PNG"):
                self.files_attached.emit([path])
                return
        super().insertFromMimeData(source)

    def inputMethodEvent(self, event):
        self.composing = bool(event.preeditString())
        super().inputMethodEvent(event)

    def keyPressEvent(self, event):
        if self._completer.popup().isVisible() and event.key() in (
            Qt.Key.Key_Return,
            Qt.Key.Key_Enter,
            Qt.Key.Key_Tab,
            Qt.Key.Key_Backtab,
            Qt.Key.Key_Escape,
        ):
            event.ignore()  # let the completion popup take it
            return
        if (
            event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
            and not (event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        ):
            if self.composing:
                super().keyPressEvent(event)
                return
            if not event.isAutoRepeat():
                self.submitted.emit()
            event.accept()
            return
        super().keyPressEvent(event)


def is_web_link(url):
    return url.scheme() in ("http", "https")


def _open_web_link(url):
    if is_web_link(url):
        QDesktopServices.openUrl(url)


class MarkdownView(QTextBrowser):
    """Auto-sizing Markdown/plain-text viewer."""

    def __init__(self, markdown=True):
        super().__init__()
        self.use_markdown = markdown
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setObjectName("MessageBody")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setWordWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.setOpenLinks(False)
        self.anchorClicked.connect(_open_web_link)
        self.document().documentLayout().documentSizeChanged.connect(self._fit)

    def loadResource(self, _type, _name):
        # AI replies and layer data are untrusted: never read a file or network path for them.
        return QImage(1, 1, QImage.Format.Format_ARGB32)

    def set_text(self, text):
        if text == getattr(self, "_source", None):
            return
        self._source = text
        if self.use_markdown:
            self.setMarkdown(text)
        else:
            self.setPlainText(text)
        self._fit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def _fit(self, *_args):
        h = max(20, ceil(self.document().size().height()) + 6)
        if h != self.minimumHeight() or h != self.maximumHeight():
            self.setFixedHeight(h)


class AttachmentChip(QFrame):
    """Removable attachment pill displayed inside the composer."""

    removed = pyqtSignal(str)

    def __init__(self, path, parent=None):
        super().__init__(parent)
        self.path = path
        self.setObjectName("AttachmentChip")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 2, 4, 2)
        layout.setSpacing(4)

        lbl = QLabel(Path(path).name or path)
        lbl.setObjectName("ChipLabel")
        lbl.setToolTip(path)
        layout.addWidget(lbl)

        btn = QToolButton()
        btn.setObjectName("ChipRemoveBtn")
        btn.setText("×")
        btn.setToolTip("Remove attachment")
        btn.setCursor(Qt.CursorShape.PointingHandCursor)
        btn.clicked.connect(lambda: self.removed.emit(self.path))
        layout.addWidget(btn)


def _role_kind(role):
    if role == "You":
        return "user"
    if role in ("QGIS error", "Error"):
        return "error"
    if role == "QGIS output":
        return "output"
    return "agent"


class MessageCard(QWidget):
    choice_clicked = pyqtSignal(str)
    undo_clicked = pyqtSignal(str)

    def __init__(self, role, text, code="", snapshot_path=""):
        super().__init__()
        self.role = role
        self.role_kind = _role_kind(role)
        self.snapshot_path = snapshot_path

        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self._code = None
        if self.role_kind == "user":
            outer.addSpacing(32)

        self.card = QFrame()
        self.card.setObjectName("MessageCard")
        self.card.setProperty("roleKind", self.role_kind)
        outer.addWidget(self.card, 1)

        layout = QVBoxLayout(self.card)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(6)

        self._build_title(layout, role)
        is_agent = role not in ("You", "Error", "QGIS error")
        self.body = MarkdownView(markdown=is_agent)
        layout.addWidget(self.body)
        if self.log_toggle is not None:
            self.body.setVisible(self.log_toggle.isChecked())

        self._build_code_header(layout)
        self._build_code_view(layout)
        self._build_choices(layout)
        self.choice_buttons = []
        self.set_content(text, code, snapshot_path)

    def _build_title(self, layout, role):
        """Add the card title: a fold toggle for logs, a badge for the assistant, else a label."""
        self.log_toggle = None
        if self.role_kind in ("output", "error"):
            self.log_toggle = QToolButton()
            self.log_toggle.setObjectName("LogToggle")
            self.log_toggle.setText(role)
            self.log_toggle.setCheckable(True)
            self.log_toggle.setChecked(self.role_kind == "error")
            self.log_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            self.log_toggle.setArrowType(
                Qt.ArrowType.DownArrow if self.log_toggle.isChecked() else Qt.ArrowType.RightArrow
            )
            self.log_toggle.toggled.connect(self._toggle_log)
            layout.addWidget(self.log_toggle)
        elif self.role_kind == "agent":
            hdr = QHBoxLayout()
            hdr.setSpacing(6)
            badge = QLabel("AI")
            badge.setObjectName("RoleBadge")
            hdr.addWidget(badge)
            title = QLabel(role)
            title.setObjectName("RoleTitle")
            hdr.addWidget(title)
            hdr.addStretch()
            layout.addLayout(hdr)
        else:
            title = QLabel(role)
            title.setObjectName("RoleTitle")
            layout.addWidget(title)

    def _build_code_header(self, layout):
        """Add the bar with the code fold toggle, Copy and Undo."""
        self.code_header = QFrame()
        self.code_header.setObjectName("CodeHeader")
        code_bar = QHBoxLayout(self.code_header)
        code_bar.setContentsMargins(6, 3, 6, 3)
        code_bar.setSpacing(4)

        self.code_toggle = QToolButton()
        self.code_toggle.setObjectName("CodeToggle")
        self.code_toggle.setText("Python code")
        self.code_toggle.setCheckable(True)
        self.code_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.code_toggle.setArrowType(Qt.ArrowType.RightArrow)
        self.code_toggle.toggled.connect(self._toggle_code)
        code_bar.addWidget(self.code_toggle)
        code_bar.addStretch()

        self.copy_btn = _make_action_button("copy", "Copy code", object_name="CodeActionBtn")
        self.copy_btn.clicked.connect(self._copy_code)
        code_bar.addWidget(self.copy_btn)

        self.undo_btn = _make_action_button("undo", "Undo: restore the snapshot", object_name="CodeActionBtn")
        self.undo_btn.clicked.connect(lambda: self.undo_clicked.emit(self.snapshot_path))
        code_bar.addWidget(self.undo_btn)
        layout.addWidget(self.code_header)

    def _build_code_view(self, layout):
        """Add the read-only code box, hidden until unfolded."""
        self.code_view = QPlainTextEdit()
        self.code_view.setObjectName("CodeView")
        self.code_view.setReadOnly(True)
        self.code_view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.code_view.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.code_view.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.code_view.hide()
        layout.addWidget(self.code_view)

    def _build_choices(self, layout):
        """Add the row for answer buttons, hidden until there are choices."""
        self.choices_widget = QWidget()
        self.choices_layout = FlowLayout(self.choices_widget, spacing=6)
        self.choices_layout.setContentsMargins(0, 2, 0, 0)
        self.choices_widget.hide()
        layout.addWidget(self.choices_widget)

    def _toggle_log(self, checked):
        if self.log_toggle is not None:
            self.log_toggle.setArrowType(Qt.ArrowType.DownArrow if checked else Qt.ArrowType.RightArrow)
            self.body.setVisible(checked)

    def _fit_code_height(self):
        lines = max(1, self.code_view.document().blockCount())
        line_h = self.code_view.fontMetrics().lineSpacing()
        h = min(max(60, lines * line_h + 16), 320)
        self.code_view.setFixedHeight(h)

    def _copy_code(self):
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(self.code_view.toPlainText())
            self.copy_btn.setIcon(line_icon("check", "#22c55e"))
            # The button is the timer's context, so nothing fires after the card is deleted.
            QTimer.singleShot(1500, self.copy_btn, self._reset_copy_icon)

    def _reset_copy_icon(self):
        self.copy_btn.setIcon(line_icon("copy", "#e5e7eb"))

    def _toggle_code(self, checked):
        self.code_toggle.setArrowType(Qt.ArrowType.DownArrow if checked else Qt.ArrowType.RightArrow)
        self.code_view.setVisible(checked and bool(self.code_view.toPlainText().strip()))
        if checked:
            self._fit_code_height()

    def set_content(self, text, code="", snapshot_path=None):
        self.body.set_text(text)
        if snapshot_path is not None:
            self.snapshot_path = snapshot_path
        has_code = bool(code and code.strip())
        if code != self._code:
            self._code = code
            self.code_view.setPlainText(code)
            self._fit_code_height()
        self.code_header.setVisible(has_code or bool(self.snapshot_path))
        self.code_toggle.setVisible(has_code)
        self.copy_btn.setVisible(has_code)
        self.undo_btn.setVisible(bool(self.snapshot_path))
        self.code_view.setVisible(has_code and self.code_toggle.isChecked())

    def expand_code(self):
        self.code_toggle.setChecked(True)

    def set_choices(self, choices):
        for btn in self.choice_buttons:
            self.choices_layout.removeWidget(btn)
            btn.deleteLater()
        self.choice_buttons.clear()
        for choice in choices:
            btn = QPushButton(choice)
            btn.setObjectName("ChoicePill")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _=False, c=choice: self.choice_clicked.emit(c))
            self.choices_layout.addWidget(btn)
            self.choice_buttons.append(btn)
        self.choices_widget.setVisible(bool(choices))


class QgisCodeDock(QDockWidget):
    _models_loaded = pyqtSignal(str, list)

    def __init__(self, iface):
        super().__init__("QGIS_code", iface.mainWindow())
        self.setObjectName("QgisCodeDock")
        self.iface = iface
        self._pick_tool = None
        self._prev_tool = None
        self.session = ChatSession(self, iface)
        self.cards = []
        self.attachments = []
        self._model_cache = {}
        self._dark_theme = None
        self._follow = True  # keep the newest message in view until the user scrolls up
        self._pending_updates = {}
        self._update_timer = QTimer(self)  # coalesces streaming re-renders
        self._update_timer.setSingleShot(True)
        self._update_timer.setInterval(80)
        self._update_timer.timeout.connect(self._flush_updates)

        self._connect_signals()
        root = QWidget()
        root.setObjectName("QgisCodeRoot")
        self.root_widget = root
        layout = QVBoxLayout(root)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        self._build_header(layout)
        self._build_transcript(layout)
        self._build_approval_box(layout)
        self.status_label = QLabel()
        self.status_label.setObjectName("StatusLabel")
        self.status_label.hide()
        layout.addWidget(self.status_label)

        self._build_composer(layout)
        self.setWidget(root)
        self._apply_theme(force=True)
        self.session.restore()
        self._refresh_header()

    def _connect_signals(self):
        """Route session events to the UI."""
        self._models_loaded.connect(self._apply_models)
        self.session.message_added.connect(self._on_message_added)
        self.session.message_updated.connect(self._on_message_updated)
        self.session.approval_requested.connect(self._on_approval_requested)
        self.session.question_asked.connect(self._on_question_asked)
        self.session.status_changed.connect(self._on_status_changed)
        self.session.busy_changed.connect(self._on_busy_changed)
        self.session.reset.connect(self._rebuild_transcript)
        self.session.sessions_changed.connect(self._refresh_header)

    def _build_header(self, layout):
        """Add the provider and session selectors with their buttons."""
        header = QHBoxLayout()
        header.setSpacing(4)
        self.provider_combo = self._make_compact_combo(min_width=76)
        for pid, spec in PROVIDERS.items():
            self.provider_combo.addItem(spec.label, pid)
        self.provider_combo.currentIndexChanged.connect(self._on_provider_changed)
        header.addWidget(self.provider_combo)

        self.session_combo = self._make_compact_combo(min_width=90)
        self.session_combo.currentIndexChanged.connect(self._on_session_selected)
        header.addWidget(self.session_combo, 1)

        self.new_btn = _make_action_button("new", "New session")
        self.new_btn.clicked.connect(lambda: self.session.new_session(self.provider_combo.currentData()))
        header.addWidget(self.new_btn)

        self.settings_btn = _make_action_button("settings", "Settings")
        self.settings_btn.clicked.connect(self._open_settings)
        header.addWidget(self.settings_btn)
        layout.addLayout(header)

    def _build_transcript(self, layout):
        """Add the scrollable message list."""
        self.scroll = QScrollArea()
        self.scroll.setObjectName("TranscriptScroll")
        self.scroll.setWidgetResizable(True)
        self.transcript_widget = QWidget()
        self.transcript_widget.setObjectName("TranscriptWidget")
        self.transcript_layout = QVBoxLayout(self.transcript_widget)
        self.transcript_layout.setContentsMargins(2, 4, 2, 4)
        self.transcript_layout.setSpacing(8)

        self.starter_card = self._build_starter_card()
        self.transcript_layout.addWidget(self.starter_card)
        self.transcript_layout.addStretch()
        self.scroll.setWidget(self.transcript_widget)
        # Card heights settle after insertion, so follow the range changes rather than guessing when.
        bar = self.scroll.verticalScrollBar()
        bar.rangeChanged.connect(self._on_scroll_range_changed)
        bar.valueChanged.connect(self._on_scrolled)
        layout.addWidget(self.scroll, 1)

    def _build_approval_box(self, layout):
        """Add the Run / Cancel box shown when code needs approval."""
        self.approval_box = QFrame()
        self.approval_box.setObjectName("ApprovalBox")
        app_layout = QVBoxLayout(self.approval_box)
        app_layout.setContentsMargins(10, 8, 10, 8)
        self.approval_label = QLabel()
        self.approval_label.setWordWrap(True)
        self.approval_label.setTextFormat(Qt.TextFormat.PlainText)  # the text comes from the model
        app_layout.addWidget(self.approval_label)
        app_btns = QHBoxLayout()
        self.run_once_btn = QPushButton("Run Python")
        self.run_once_btn.setObjectName("PrimaryBtn")
        self.run_once_btn.clicked.connect(self._approve_once)
        self.reject_btn = QPushButton("Cancel")
        self.reject_btn.clicked.connect(self.session.cancel)
        app_btns.addStretch()
        app_btns.addWidget(self.reject_btn)
        app_btns.addWidget(self.run_once_btn)
        app_layout.addLayout(app_btns)
        self.approval_box.hide()
        layout.addWidget(self.approval_box)

    def _build_composer_controls(self, comp_layout):
        """Add the button and selector row under the input."""
        controls = QHBoxLayout()
        controls.setSpacing(4)
        self.attach_btn = _make_action_button("attach", "Attach files or images")
        self.attach_btn.clicked.connect(self._attach_files)
        controls.addWidget(self.attach_btn)

        self.prompts_btn = _make_action_button("prompts", "Favorite and recent prompts")
        self.prompts_btn.clicked.connect(self._show_prompts_menu)
        controls.addWidget(self.prompts_btn)

        self.approval_combo = self._make_compact_combo(min_width=58)
        for label, mode in (("Plan", "plan"), ("Ask", "ask"), ("Auto", "auto"), ("Full auto", "full_auto")):
            self.approval_combo.addItem(label, mode)
        self.approval_combo.currentIndexChanged.connect(self._on_approval_mode_changed)
        controls.addWidget(self.approval_combo)

        self.model_combo = self._make_compact_combo(min_width=70)
        self.model_combo.currentIndexChanged.connect(self._on_model_changed)
        controls.addWidget(self.model_combo, 1)

        self.effort_combo = self._make_compact_combo(min_width=62)
        for lvl in ("low", "medium", "high", "xhigh", "max"):
            self.effort_combo.addItem(lvl.capitalize(), lvl)
        self.effort_combo.currentIndexChanged.connect(self._on_effort_changed)
        controls.addWidget(self.effort_combo)

        self.send_btn = _make_action_button("send", "Send prompt (Enter)", object_name="PrimaryBtn")
        self.send_btn.clicked.connect(self._submit)
        controls.addWidget(self.send_btn)

        self.stop_btn = _make_action_button("stop", "Stop generation")
        self.stop_btn.clicked.connect(self.session.cancel)
        self.stop_btn.hide()
        controls.addWidget(self.stop_btn)
        comp_layout.addLayout(controls)

    def _build_composer(self, layout):
        """Add the attachment chips, the input and its controls."""
        self.composer_frame = QFrame()
        self.composer_frame.setObjectName("ComposerFrame")
        self.composer_frame.setProperty("focused", False)
        comp_layout = QVBoxLayout(self.composer_frame)
        comp_layout.setContentsMargins(8, 6, 8, 6)
        comp_layout.setSpacing(4)

        self.chips_widget = QWidget()
        self.chips_layout = FlowLayout(self.chips_widget, spacing=4)
        self.chips_layout.setContentsMargins(0, 0, 0, 2)
        self.chips_widget.hide()
        comp_layout.addWidget(self.chips_widget)

        self.input = ChatInput()
        self.input.setFixedHeight(72)
        self.input.setPlaceholderText("Ask QGIS_code (Enter to send, Shift+Enter for newline, @ for layers / @point / @area)…")
        self.input.submitted.connect(self._submit)
        self.input.files_attached.connect(self._add_attachments)
        self.input.candidates_provider = self._mention_candidates
        self.input.pick_requested.connect(self._start_pick)
        self.input.focus_changed.connect(self._on_input_focus_changed)
        comp_layout.addWidget(self.input)

        self._build_composer_controls(comp_layout)
        layout.addWidget(self.composer_frame)

    def _make_compact_combo(self, min_width=64):
        combo = QComboBox()
        combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(5)
        combo.setMinimumWidth(min_width)
        return combo

    def _build_starter_card(self):
        card = QFrame()
        card.setObjectName("StarterCard")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(14, 14, 14, 14)
        layout.setSpacing(8)

        title = QLabel("QGIS_code")
        title.setObjectName("StarterTitle")
        layout.addWidget(title)

        sub = QLabel("Run PyQGIS, Processing and map operations in natural language. "
                     "Set a reply language under Settings > General.")
        sub.setObjectName("StarterSubtitle")
        sub.setWordWrap(True)
        layout.addWidget(sub)

        for prompt in _STARTER_PROMPTS:
            btn = QPushButton(prompt)
            btn.setObjectName("StarterBtn")
            btn.setToolTip(prompt)
            btn.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)  # fit narrow docks
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _=False, p=prompt: self.session.submit(p))
            layout.addWidget(btn)
        return card

    def _apply_theme(self, force=False):
        dark = is_dark_theme(self)
        if force or dark != self._dark_theme:
            self._dark_theme = dark
            self.root_widget.setStyleSheet(build_dock_stylesheet(dark))
            _tint_icons(self.root_widget, dark)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.PaletteChange, QEvent.Type.ApplicationPaletteChange):
            self._apply_theme()

    def _on_input_focus_changed(self, focused):
        self.composer_frame.setProperty("focused", focused)
        style = self.composer_frame.style()
        if style is not None:
            style.unpolish(self.composer_frame)
            style.polish(self.composer_frame)

    def _refresh_header(self):
        pid = self.session.provider
        self.provider_combo.blockSignals(True)
        self.provider_combo.setCurrentIndex(max(0, self.provider_combo.findData(pid)))
        self.provider_combo.blockSignals(False)

        self.session_combo.blockSignals(True)
        self.session_combo.clear()
        for sid, title, _ in self.session.store.list():
            self.session_combo.addItem(title, sid)
        self.session_combo.setCurrentIndex(self.session_combo.findData(self.session.session_id))
        self.session_combo.blockSignals(False)

        self.approval_combo.blockSignals(True)
        self.approval_combo.setCurrentIndex(max(0, self.approval_combo.findData(self.session.options["approval_mode"])))
        self.approval_combo.blockSignals(False)

        self.effort_combo.blockSignals(True)
        self.effort_combo.setCurrentIndex(max(0, self.effort_combo.findData(self.session.options[f"{pid}_effort"])))
        self.effort_combo.blockSignals(False)

        self._load_models(pid)

    def _load_models(self, pid):
        exe = self.session.options[f"{pid}_executable"]
        if (pid, exe) in self._model_cache:
            self._apply_models(pid, self._model_cache[(pid, exe)])
            return
        self._apply_models(pid, [("Default", "")])

        def _fetch():
            rows = list_models(pid, exe)
            try:
                self._models_loaded.emit(pid, rows)
            except RuntimeError:
                pass

        threading.Thread(target=_fetch, daemon=True).start()

    def _apply_models(self, pid, rows):
        exe = self.session.options[f"{pid}_executable"]
        self._model_cache[(pid, exe)] = rows
        if pid != self.session.provider:
            return
        self.model_combo.blockSignals(True)
        self.model_combo.clear()
        for label, mid in rows:
            self.model_combo.addItem(label, mid)
        saved = self.session.options[f"{pid}_model"]
        idx = self.model_combo.findData(saved)
        if idx < 0 and saved:
            self.model_combo.addItem(saved, saved)
            idx = self.model_combo.count() - 1
        self.model_combo.setCurrentIndex(max(0, idx))
        self.model_combo.blockSignals(False)

    def _on_provider_changed(self):
        pid = self.provider_combo.currentData()
        if pid and pid != self.session.provider:
            self.session.new_session(pid)

    def _on_session_selected(self):
        sid = self.session_combo.currentData()
        if sid and sid != self.session.session_id and not self.session.running:
            self.session.load(sid)

    def _on_approval_mode_changed(self):
        mode = self.approval_combo.currentData()
        if mode not in ("ask", "plan"):
            ans = QMessageBox.warning(
                self, "Automatic Execution",
                f"Switch to {mode}? Generated Python will run with QGIS permissions.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if ans != QMessageBox.StandardButton.Yes:
                self._refresh_header()
                return
        self.session.update_options({"approval_mode": mode})

    def _on_model_changed(self):
        mid = self.model_combo.currentData() or ""
        self.session.update_options({f"{self.session.provider}_model": mid})

    def _on_effort_changed(self):
        eff = self.effort_combo.currentData() or "medium"
        self.session.update_options({f"{self.session.provider}_effort": eff})

    def _refresh_attachment_chips(self):
        while self.chips_layout.count():
            item = self.chips_layout.takeAt(0)
            w = item.widget() if item else None
            if w is not None:
                w.deleteLater()
        for path in self.attachments:
            chip = AttachmentChip(path)
            chip.removed.connect(self._remove_attachment)
            self.chips_layout.addWidget(chip)
        self.chips_widget.setVisible(bool(self.attachments))

    def _remove_attachment(self, path):
        if path in self.attachments:
            self.attachments.remove(path)
            self._refresh_attachment_chips()

    def _add_attachments(self, paths):
        for p in paths:
            if p not in self.attachments:
                self.attachments.append(p)
        self._refresh_attachment_chips()

    def _attach_files(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Attach files")
        if paths:
            self._add_attachments(paths)

    def _submit(self):
        text = self.input.toPlainText()
        if not text.strip() and not self.attachments:
            return
        self.input.clear()
        atts, self.attachments = self.attachments, []
        self._refresh_attachment_chips()
        self.session.submit(text, atts, context=build_context(text, self._layer_infos()))

    def _show_prompts_menu(self):
        lib = self.session.prompts
        menu = QMenu(self)

        def label(text):
            one = " ".join(text.split())
            return one if len(one) <= 60 else one[:57] + "..."

        def insert(text):
            self.input.setPlainText(text)
            self.input.moveCursor(QTextCursor.MoveOperation.End)
            self.input.setFocus()

        save = menu.addAction("Save current input as favorite")
        save.setEnabled(bool(self.input.toPlainText().strip()))
        save.triggered.connect(lambda: lib.set_favorite(self.input.toPlainText()))
        favorites, recent = lib.favorites(), lib.recent()
        if favorites:
            menu.addSection("Favorites")
            for text in favorites:
                menu.addAction(label(text)).triggered.connect(lambda _=False, t=text: insert(t))
        if recent:
            menu.addSection("Recent")
            for text in recent:
                menu.addAction(label(text)).triggered.connect(lambda _=False, t=text: insert(t))
        if favorites or recent:
            manage = menu.addMenu("Manage")
            for text in recent:
                manage.addAction("Pin: " + label(text)).triggered.connect(
                    lambda _=False, t=text: lib.set_favorite(t, True)
                )
            for text in favorites:
                manage.addAction("Unpin: " + label(text)).triggered.connect(
                    lambda _=False, t=text: lib.set_favorite(t, False)
                )
            for text in favorites + recent:
                manage.addAction("Delete: " + label(text)).triggered.connect(
                    lambda _=False, t=text: lib.remove(t)
                )
        menu.exec(self.prompts_btn.mapToGlobal(QPoint(0, -menu.sizeHint().height())))

    def _mention_candidates(self):
        return sorted({lyr.name() for lyr in QgsProject.instance().mapLayers().values()}, key=str.casefold)

    def _layer_infos(self):
        infos = {}
        for lyr in QgsProject.instance().mapLayers().values():
            is_vector = hasattr(lyr, "fields") and hasattr(lyr, "geometryType")
            info = {
                "id": lyr.id(),
                "name": lyr.name(),
                "kind": "vector" if is_vector else "raster/other",
                "crs": lyr.crs().authid() if lyr.crs().isValid() else "",
            }
            if is_vector:
                info["geometry"] = QgsWkbTypes.displayString(lyr.wkbType())
                info["count"] = lyr.featureCount() if lyr.providerType() != "wfs" else None
                info["fields"] = [f.name() for f in lyr.fields()][:20]
            infos[lyr.name()] = info
        return infos

    def _start_pick(self, kind):
        canvas = self.iface.mapCanvas()
        self._stop_pick()
        self._prev_tool = canvas.mapTool()
        if kind == "point":
            tool = QgsMapToolEmitPoint(canvas)
            tool.canvasClicked.connect(
                lambda pt, _btn: self._finish_pick(format_point(pt.x(), pt.y(), self._project_crs()))
            )
            hint = "Click a point on the map"
        else:
            tool = QgsMapToolExtent(canvas)
            tool.extentChanged.connect(
                lambda r: self._finish_pick(
                    format_area(r.xMinimum(), r.yMinimum(), r.xMaximum(), r.yMaximum(), self._project_crs())
                )
            )
            hint = "Drag a rectangle on the map"
        self._pick_tool = tool
        canvas.setMapTool(tool)
        self.iface.mainWindow().statusBar().showMessage(hint, 15000)

    def _project_crs(self):
        crs = QgsProject.instance().crs()
        return crs.authid() if crs.isValid() else ""

    def _finish_pick(self, token):
        self._stop_pick()
        self.input.insertPlainText(token + " ")
        self.input.setFocus()

    def _stop_pick(self):
        canvas = self.iface.mapCanvas()
        if self._pick_tool is not None:
            canvas.unsetMapTool(self._pick_tool)
            self._pick_tool = None
            if self._prev_tool is not None:
                canvas.setMapTool(self._prev_tool)
            self._prev_tool = None

    def _on_scrolled(self, value):
        self._follow = self.scroll.verticalScrollBar().maximum() - value <= 40

    def _on_scroll_range_changed(self, _minimum, maximum):
        if self._follow:
            self.scroll.verticalScrollBar().setValue(maximum)

    def _scroll_to_bottom(self):
        self._follow = True
        sb = self.scroll.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _on_message_added(self, msg):
        self._flush_updates()
        card = MessageCard(msg["role"], msg["text"], msg.get("code", ""), msg.get("snapshot_path", ""))
        card.choice_clicked.connect(lambda c: self.session.submit(c))
        card.undo_clicked.connect(self.session.undo_snapshot)
        self.cards.append(card)
        self.starter_card.hide()
        _tint_icons(card, self._dark_theme)
        self.transcript_layout.insertWidget(self.transcript_layout.count() - 1, card)
        if msg["role"] == "You":  # sending always jumps back to the latest message
            self._scroll_to_bottom()

    def _on_message_updated(self, index, msg):
        self._pending_updates[index] = msg
        if not self._update_timer.isActive():
            self._update_timer.start()

    def _flush_updates(self):
        self._update_timer.stop()
        pending, self._pending_updates = self._pending_updates, {}
        for index, msg in pending.items():
            if 0 <= index < len(self.cards):
                self.cards[index].set_content(msg["text"], msg.get("code", ""))

    def _rebuild_transcript(self):
        self._pending_updates.clear()
        for card in self.cards:
            card.hide()
            card.deleteLater()
        self.cards.clear()
        for msg in self.session.messages:
            self._on_message_added(msg)
        self.starter_card.setVisible(not self.cards)
        self._scroll_to_bottom()

    def _on_approval_requested(self, _code, risk):
        self._flush_updates()  # the code must be on the card before it is expanded
        if self.cards:
            self.cards[-1].expand_code()
        self.approval_label.setText(risk)
        self.approval_box.show()

    def _approve_once(self):
        self.approval_box.hide()
        self.session.approve_code()

    def _on_question_asked(self, question, choices):
        if self.cards and choices:
            self.cards[-1].set_choices(choices)
        self.status_label.setText(f"Question: {question}")
        self.status_label.show()

    def _on_status_changed(self, text):
        self.status_label.setText(text)
        self.status_label.setVisible(bool(text))

    def _on_busy_changed(self, busy):
        self.send_btn.setVisible(not busy)
        self.stop_btn.setVisible(busy)
        self.provider_combo.setEnabled(not busy)
        self.session_combo.setEnabled(not busy)
        self.new_btn.setEnabled(not busy)
        if not busy:
            self.approval_box.hide()

    def _open_settings(self):
        dlg = SettingsDialog(self.session.options, self)
        if dlg.exec():
            self._model_cache.clear()
            self.session.update_options(dlg.values())

    def shutdown(self):
        self.session.shutdown()
