"""Theme detection and QSS styling for QGIS_code dock UI."""
from qgis.PyQt.QtGui import QPalette
from qgis.PyQt.QtWidgets import QApplication

PALETTES = {
    "dark": {
        "bg": "#1e1f22",
        "surface": "#2b2d30",
        "surface_alt": "#26282b",
        "user_bg": "#1e3a5f",
        "user_border": "#3b82f6",
        "code_bg": "#16171a",
        "code_header_bg": "#202226",
        "accent": "#3b82f6",
        "accent_hover": "#60a5fa",
        "accent_text": "#ffffff",
        "success": "#22c55e",
        "error": "#ef4444",
        "border": "#393b40",
        "text": "#e6e8eb",
        "muted": "#9ca3af",
        "badge_bg": "#374151",
        "chip_bg": "#313338",
    },
    "light": {
        "bg": "#f6f7f9",
        "surface": "#ffffff",
        "surface_alt": "#f0f2f5",
        "user_bg": "#eff6ff",
        "user_border": "#2563eb",
        "code_bg": "#1e293b",
        "code_header_bg": "#0f172a",
        "accent": "#2563eb",
        "accent_hover": "#1d4ed8",
        "accent_text": "#ffffff",
        "success": "#16a34a",
        "error": "#dc2626",
        "border": "#d1d5db",
        "text": "#1f2937",
        "muted": "#6b7280",
        "badge_bg": "#e5e7eb",
        "chip_bg": "#e5e7eb",
    },
}


def is_dark_theme(widget=None):
    """Return True if the active Qt palette uses a dark window background."""
    pal = widget.palette() if widget is not None else None
    if pal is None:
        app = QApplication.instance()
        pal = app.palette() if app is not None else QPalette()
    bg_color = pal.color(QPalette.ColorRole.Window)
    if not bg_color.isValid():
        bg_color = pal.color(QPalette.ColorRole.Base)
    return bg_color.lightness() < 128


def get_palette(dark=None, widget=None):
    """Return the semantic color dictionary for dark or light mode."""
    if dark is None:
        dark = is_dark_theme(widget)
    return PALETTES["dark" if dark else "light"]


def build_dock_stylesheet(dark):
    """Build QSS for QgisCodeDock and its child components."""
    p = get_palette(dark=dark)
    return f"""
QWidget#QgisCodeRoot {{
    background-color: {p["bg"]};
    color: {p["text"]};
}}
QScrollArea#TranscriptScroll, QWidget#TranscriptWidget {{
    background-color: {p["bg"]};
    border: none;
}}
QFrame#MessageCard {{
    background-color: {p["surface"]};
    border: none;
    border-radius: 12px;
}}
QFrame#MessageCard[roleKind="user"] {{
    background-color: {p["user_bg"]};
    border-radius: 14px;
}}
QScrollBar:vertical {{
    background: transparent;
    width: 8px;
    margin: 0px;
}}
QScrollBar::handle:vertical {{
    background: {p["border"]};
    border-radius: 4px;
    min-height: 28px;
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0px;
}}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    background: transparent;
}}
QComboBox {{
    background-color: transparent;
    color: {p["text"]};
    border: 1px solid {p["border"]};
    border-radius: 8px;
    padding: 3px 6px;
}}
QComboBox:hover, QComboBox:focus {{
    border-color: {p["accent"]};
}}
QComboBox QAbstractItemView {{
    background-color: {p["surface"]};
    color: {p["text"]};
    selection-background-color: {p["accent"]};
    selection-color: {p["accent_text"]};
}}
QFrame#ApprovalBox QPushButton {{
    color: {p["text"]};
    background: transparent;
    border: 1px solid {p["border"]};
    border-radius: 8px;
    padding: 4px 12px;
}}
QFrame#MessageCard[roleKind="output"] {{
    background-color: {p["surface_alt"]};
    border: 1px solid {p["border"]};
    border-left: 3px solid {p["success"]};
    border-radius: 6px;
}}
QFrame#MessageCard[roleKind="error"] {{
    background-color: {p["surface_alt"]};
    border: 1px solid {p["border"]};
    border-left: 3px solid {p["error"]};
    border-radius: 6px;
}}
QTextBrowser#MessageBody {{
    background: transparent;
    border: none;
    color: {p["text"]};
}}
QFrame#ApprovalBox QLabel {{
    color: {p["text"]};
}}
QLabel#RoleBadge {{
    background-color: {p["badge_bg"]};
    color: {p["text"]};
    border-radius: 4px;
    padding: 1px 6px;
    font-size: 11px;
    font-weight: bold;
}}
QLabel#RoleTitle {{
    color: {p["text"]};
    font-weight: bold;
}}
QToolButton#LogToggle {{
    color: {p["muted"]};
    border: none;
    font-weight: bold;
    text-align: left;
}}
QFrame#CodeHeader {{
    background-color: {p["code_header_bg"]};
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    border-bottom-left-radius: 0px;
    border-bottom-right-radius: 0px;
}}
QToolButton#CodeToggle, QPushButton#CodeActionBtn {{
    color: #e5e7eb;
    background: transparent;
    border: none;
    padding: 2px 6px;
    font-size: 11px;
}}
QPushButton#CodeActionBtn:hover {{
    color: #ffffff;
    background-color: rgba(255, 255, 255, 0.10);
    border-radius: 4px;
}}
QPlainTextEdit#CodeView {{
    background-color: {p["code_bg"]};
    color: #e5e7eb;
    border: none;
    border-bottom-left-radius: 6px;
    border-bottom-right-radius: 6px;
    padding: 6px;
}}
QPushButton#ChoicePill {{
    background-color: {p["chip_bg"]};
    color: {p["text"]};
    border: 1px solid {p["border"]};
    border-radius: 12px;
    padding: 4px 10px;
    font-size: 11px;
}}
QPushButton#ChoicePill:hover {{
    border-color: {p["accent"]};
    color: {p["accent"]};
}}
QFrame#ComposerFrame {{
    background-color: {p["surface"]};
    border: 1px solid {p["border"]};
    border-radius: 16px;
}}
QFrame#ComposerFrame[focused="true"] {{
    border: 1px solid {p["accent"]};
}}
QPlainTextEdit#ChatInput {{
    background: transparent;
    color: {p["text"]};
    border: none;
}}
QFrame#AttachmentChip {{
    background-color: {p["chip_bg"]};
    border: 1px solid {p["border"]};
    border-radius: 10px;
}}
QLabel#ChipLabel {{
    color: {p["text"]};
    font-size: 11px;
}}
QToolButton#ChipRemoveBtn {{
    color: {p["muted"]};
    border: none;
    font-weight: bold;
    padding: 0px 2px;
}}
QToolButton#ChipRemoveBtn:hover {{
    color: {p["error"]};
}}
QFrame#StarterCard {{
    background-color: {p["surface"]};
    border: 1px solid {p["border"]};
    border-radius: 12px;
}}
QLabel#StarterTitle {{
    color: {p["text"]};
    font-size: 15px;
    font-weight: bold;
}}
QLabel#StarterSubtitle {{
    color: {p["muted"]};
    font-size: 12px;
}}
QPushButton#StarterBtn {{
    background-color: {p["surface_alt"]};
    color: {p["text"]};
    border: 1px solid {p["border"]};
    border-radius: 8px;
    padding: 8px 10px;
    text-align: left;
}}
QPushButton#StarterBtn:hover {{
    border-color: {p["accent"]};
    background-color: {p["user_bg"]};
}}
QFrame#ApprovalBox {{
    background-color: {p["surface"]};
    border: 1px solid {p["accent"]};
    border-radius: 8px;
}}
QPushButton#PrimaryBtn, QFrame#ApprovalBox QPushButton#PrimaryBtn {{
    background-color: {p["accent"]};
    color: {p["accent_text"]};
    border: none;
    border-radius: 13px;
    min-height: 26px;
    min-width: 26px;
    padding: 0px 4px;
    font-weight: bold;
}}
QPushButton#PrimaryBtn:hover, QFrame#ApprovalBox QPushButton#PrimaryBtn:hover {{
    background-color: {p["accent_hover"]};
}}
QToolButton#IconBtn, QPushButton#IconBtn {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 6px;
    padding: 4px;
}}
QToolButton#IconBtn:hover, QPushButton#IconBtn:hover {{
    background-color: {p["chip_bg"]};
    border-color: {p["border"]};
}}
QLabel#StatusLabel {{
    color: {p["muted"]};
    font-size: 11px;
}}
"""
