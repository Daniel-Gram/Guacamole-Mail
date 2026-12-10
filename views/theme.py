"""Guacamole Mail look and feel: avocado colors, the app stylesheet and SVG graphics."""

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

# --- Colors -----------------------------------------------------------------
CREAM = "#F7F5EC"         # App background
SURFACE = "#FFFFFF"       # Cards, lists, inputs
SKIN = "#2F3E1E"          # Dark avocado skin (sidebar)
SKIN_LIGHT = "#3E5228"
SIDEBAR_TEXT = "#E9F0D8"
SIDEBAR_MUTED = "#A9B98C"
AVOCADO = "#6A8E23"       # Primary
AVOCADO_HOVER = "#7FA82E"
AVOCADO_PRESSED = "#557219"
FLESH = "#E3EFC0"         # Selection / highlight
FLESH_BORDER = "#C9DD8E"
PIT = "#8B5A2B"           # Accent
TEXT = "#2B2B23"
TEXT_MUTED = "#6B6B5E"
BORDER = "#DAD6C4"
TOMATO = "#B5402A"        # Errors

# --- Graphics ---------------------------------------------------------------
AVOCADO_LOGO = """
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
  <path d="M32 3C22 3 18.5 15 16.5 25.5C14 37.5 10 43 11.5 51.5C13 59.5 21.5 62 32 62
           C42.5 62 51 59.5 52.5 51.5C54 43 50 37.5 47.5 25.5C45.5 15 42 3 32 3Z"
        fill="#3B5323"/>
  <path d="M32 7.5C24.5 7.5 21.5 17.5 20 26.5C17.8 37.5 14.5 42.5 15.7 50.5C17 57 23.5 58.5 32 58.5
           C40.5 58.5 47 57 48.3 50.5C49.5 42.5 46.2 37.5 44 26.5C42.5 17.5 39.5 7.5 32 7.5Z"
        fill="#C5DE7A"/>
  <path d="M32 14C27 14 24.8 21.5 23.8 28.5C22.2 38 19.8 42.5 20.6 49C21.5 53.8 26 55 32 55
           C38 55 42.5 53.8 43.4 49C44.2 42.5 41.8 38 40.2 28.5C39.2 21.5 37 14 32 14Z"
        fill="#E4EFB2"/>
  <circle cx="32" cy="42" r="10.5" fill="#8B5A2B"/>
  <circle cx="32" cy="42" r="10.5" fill="none" stroke="#6E4520" stroke-width="1.5"/>
  <ellipse cx="28.5" cy="38.5" rx="3.2" ry="2.2" fill="#B07A45" opacity="0.8"/>
</svg>
"""

_ICON_PATHS = {
    "inbox": '<path d="M3 13l3-8h12l3 8v6H3z"/><path d="M3 13h5l1.5 2.5h5L16 13h5"/>',
    "sent": '<path d="M21 3L10 14"/><path d="M21 3l-7 18-4-7-7-4z"/>',
    "spam": '<path d="M12 3l8 3v6c0 4.5-3.4 8-8 9-4.6-1-8-4.5-8-9V6z"/><path d="M12 8v5"/><path d="M12 16.5v.01"/>',
    "trash": '<path d="M4 7h16"/><path d="M9 7V4h6v3"/><path d="M6 7l1 13h10l1-13"/><path d="M10 11v6M14 11v6"/>',
    "compose": '<path d="M4 20h4L19 9l-4-4L4 16z"/><path d="M13.5 6.5l4 4"/>',
    "refresh": '<path d="M20 12a8 8 0 1 1-2.3-5.6"/><path d="M20 4v5h-5"/>',
    "logout": '<path d="M14 4h5v16h-5"/><path d="M10 8l-4 4 4 4"/><path d="M6 12h10"/>',
    "search": '<circle cx="11" cy="11" r="6"/><path d="M20 20l-4.5-4.5"/>',
    "send": '<path d="M21 3L10 14"/><path d="M21 3l-7 18-4-7-7-4z"/>',
    "reply": '<path d="M9 17l-5-5 5-5"/><path d="M20 18v-2a4 4 0 0 0-4-4H4"/>',
    "reply_all": '<path d="M7 17l-5-5 5-5"/><path d="M12 17l-5-5 5-5"/><path d="M22 18v-2a4 4 0 0 0-4-4H7"/>',
    "forward": '<path d="M15 17l5-5-5-5"/><path d="M4 18v-2a4 4 0 0 1 4-4h12"/>',
    "drafts": '<path d="M14 3H6v18h12V7z"/><path d="M14 3v4h4"/><path d="M9 13h6M9 17h4"/>',
    "attachment": '<path d="M21 11.5l-8.6 8.6a5 5 0 0 1-7.1-7.1l8.6-8.6a3.3 3.3 0 0 1 4.7 4.7l-8.6 8.6a1.7 1.7 0 0 1-2.4-2.4l7.9-7.9"/>',
    "folder": '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
    "folder_plus": '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/><path d="M12 11v4"/><path d="M10 13h4"/>',
    "plus": '<path d="M12 5v14"/><path d="M5 12h14"/>',
    "contacts": '<circle cx="12" cy="8" r="4"/><path d="M4 21c0-4 3.6-7 8-7s8 3 8 7"/>',
    "chevron_down": '<path d="M6 9l6 6 6-6"/>',
    "chevron_right": '<path d="M9 6l6 6-6 6"/>',
    "edit": '<path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z"/>',
    "more": '<circle cx="5" cy="12" r="1"/><circle cx="12" cy="12" r="1"/><circle cx="19" cy="12" r="1"/>',
    "filter": '<path d="M4 6h16"/><path d="M7 12h10"/><path d="M10 18h4"/>',
}


def icon_svg(name, color):
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
        f'stroke="{color}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
        f"{_ICON_PATHS[name]}</svg>"
    )


def svg_pixmap(svg, size=64):
    """Renders an SVG string to a transparent pixmap (sharp on HiDPI screens)."""
    scale = 2
    pixmap = QPixmap(size * scale, size * scale)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    QSvgRenderer(QByteArray(svg.encode("utf-8"))).render(painter, QRectF(0, 0, size * scale, size * scale))
    painter.end()
    pixmap.setDevicePixelRatio(scale)
    return pixmap


def svg_icon(svg, size=64):
    return QIcon(svg_pixmap(svg, size))


def icon(name, color=TEXT):
    return svg_icon(icon_svg(name, color), 24)


def dot_icon(color, size=10):
    """Small round dot used to mark unread mail."""
    return svg_icon(
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10">'
        f'<circle cx="5" cy="5" r="4" fill="{color}"/></svg>',
        size,
    )


# --- Stylesheet -------------------------------------------------------------
APP_STYLESHEET = f"""
* {{
    font-size: 13px;
    color: {TEXT};
}}
QMainWindow, QDialog {{
    background: {CREAM};
}}
QToolTip {{
    background: {SKIN};
    color: {SIDEBAR_TEXT};
    border: none;
    padding: 4px 8px;
}}

/* Menu bar and menus */
QMenuBar {{
    background: {CREAM};
    border-bottom: 1px solid {BORDER};
    padding: 2px 6px;
}}
QMenuBar::item {{
    padding: 4px 10px;
    border-radius: 6px;
    background: transparent;
}}
QMenuBar::item:selected {{ background: {FLESH}; }}
QMenu {{
    background: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: 8px;
    padding: 6px;
}}
QMenu::item {{
    padding: 6px 24px 6px 12px;
    border-radius: 6px;
}}
QMenu::item:selected {{ background: {FLESH}; }}
QMenu::separator {{
    height: 1px;
    background: {BORDER};
    margin: 4px 8px;
}}

/* Sidebar */
QGroupBox#sidebar {{
    background: {SKIN};
    border: none;
    border-radius: 12px;
    margin: 0;
    padding: 0;
}}
QGroupBox#sidebar QLabel {{
    color: {SIDEBAR_TEXT};
    background: transparent;
}}
QLabel#appTitle {{
    font-size: 17px;
    font-weight: bold;
}}
QLabel#appSubtitle, QLabel#accountLabel {{
    color: {SIDEBAR_MUTED};
    font-size: 11px;
}}
QPushButton[nav="true"] {{
    color: {SIDEBAR_TEXT};
    background: transparent;
    border: none;
    border-radius: 8px;
    padding: 9px 12px;
    text-align: left;
    font-size: 14px;
}}
QPushButton[nav="true"]:hover {{ background: {SKIN_LIGHT}; }}
QPushButton[nav="true"]:checked {{
    background: {AVOCADO};
    color: white;
    font-weight: bold;
}}
QPushButton[navRoot="true"] {{
    color: {SIDEBAR_MUTED};
    background: transparent;
    border: none;
    border-radius: 6px;
    padding: 6px 8px;
    text-align: left;
    font-size: 12px;
    font-weight: bold;
}}
QPushButton[navRoot="true"]:hover {{
    background: {SKIN_LIGHT};
    color: {SIDEBAR_TEXT};
}}
QPushButton[navSub="true"] {{
    color: {SIDEBAR_TEXT};
    background: transparent;
    border: none;
    border-radius: 8px;
    padding: 7px 10px 7px 22px;
    text-align: left;
    font-size: 13px;
}}
QPushButton[navSub="true"]:hover {{ background: {SKIN_LIGHT}; }}
QPushButton[navSub="true"]:checked {{
    background: {AVOCADO};
    color: white;
    font-weight: bold;
}}
QPushButton[navIcon="true"] {{
    background: transparent;
    border: none;
    border-radius: 6px;
    padding: 4px;
    min-width: 24px;
    max-width: 24px;
    min-height: 24px;
    max-height: 24px;
}}
QPushButton[navIcon="true"]:hover {{ background: {SKIN_LIGHT}; }}
QScrollArea#folderScroll, QScrollArea#folderScroll > QWidget > QWidget {{
    background: transparent;
    border: none;
}}

/* Buttons */
QPushButton {{
    background: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: 8px;
    padding: 7px 16px;
}}
QPushButton:hover {{
    border-color: {AVOCADO};
    background: #FBFCF5;
}}
QPushButton:pressed {{ background: {FLESH}; }}
QPushButton:disabled {{ color: {TEXT_MUTED}; }}
QPushButton[primary="true"] {{
    background: {AVOCADO};
    color: white;
    border: none;
    font-weight: bold;
    padding: 10px 18px;
}}
QPushButton[primary="true"]:hover {{ background: {AVOCADO_HOVER}; }}
QPushButton[primary="true"]:pressed {{ background: {AVOCADO_PRESSED}; }}
QPushButton[primary="true"]:disabled {{ background: {SIDEBAR_MUTED}; }}
QPushButton[link="true"] {{
    background: transparent;
    border: none;
    color: {AVOCADO_PRESSED};
    padding: 2px 0;
    text-align: left;
    font-weight: bold;
}}
QPushButton[link="true"]:hover {{ color: {AVOCADO}; }}

/* Inputs */
QLineEdit, QTextEdit, QPlainTextEdit, QSpinBox {{
    background: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: 8px;
    padding: 7px 10px;
    min-height: 20px;
    selection-background-color: {FLESH_BORDER};
    selection-color: {TEXT};
}}
QLineEdit:focus, QTextEdit:focus, QPlainTextEdit:focus, QSpinBox:focus {{
    border: 2px solid {AVOCADO};
    padding: 6px 9px;
}}
QLineEdit#searchBar {{
    border-radius: 18px;
    padding-left: 8px;
}}

/* Search filters panel & controls */
QPushButton#filterToggle {{
    border-radius: 18px;
    padding: 6px 12px;
    min-height: 22px;
}}
QPushButton#filterToggle:checked, QPushButton#filterToggle[active="true"] {{
    background: {FLESH};
    border-color: {AVOCADO};
    color: {SKIN};
    font-weight: bold;
}}
QFrame#filterPanel {{
    background: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: 12px;
}}
QFrame#filterPanel QLabel {{
    color: {TEXT_MUTED};
    font-size: 12px;
    background: transparent;
}}
QPushButton[chip="true"] {{
    background: {CREAM};
    border: 1px solid {BORDER};
    border-radius: 14px;
    padding: 4px 12px;
    font-size: 12px;
}}
QPushButton[chip="true"]:hover {{
    border-color: {AVOCADO};
}}
QPushButton[chip="true"]:checked {{
    background: {FLESH};
    border-color: {AVOCADO};
    color: {SKIN};
    font-weight: bold;
}}
QLabel#filterSummary {{
    color: {TEXT_MUTED};
    font-size: 12px;
    background: transparent;
}}
QComboBox, QDateEdit {{
    background: {SURFACE};
    color: {TEXT};
    border: 1px solid {BORDER};
    border-radius: 8px;
    padding: 4px 8px;
    min-height: 20px;
}}
QComboBox:hover, QDateEdit:hover {{
    border-color: {AVOCADO};
}}
QComboBox:focus, QDateEdit:focus {{
    border: 2px solid {AVOCADO};
    padding: 3px 7px;
}}
QComboBox::drop-down, QDateEdit::drop-down {{
    border: none;
    width: 20px;
}}
QComboBox QAbstractItemView {{
    background: {SURFACE};
    color: {TEXT};
    border: 1px solid {BORDER};
    selection-background-color: {FLESH};
    selection-color: {TEXT};
    outline: none;
}}
QCheckBox {{
    spacing: 5px;
    color: {TEXT};
    background: transparent;
}}
QCalendarWidget QWidget {{
    background: {SURFACE};
    color: {TEXT};
}}
QCalendarWidget QWidget#qt_calendar_navigationbar {{
    background: {SKIN};
}}
QCalendarWidget QToolButton {{
    color: {SIDEBAR_TEXT};
    background: transparent;
    border: none;
    padding: 4px 6px;
    font-weight: bold;
}}
QCalendarWidget QToolButton:hover {{
    background: {SKIN_LIGHT};
    border-radius: 4px;
}}
QCalendarWidget QAbstractItemView {{
    background: {SURFACE};
    color: {TEXT};
    selection-background-color: {AVOCADO};
    selection-color: white;
}}

/* Content area */
QGroupBox#content {{
    background: transparent;
    border: none;
    margin: 0;
    padding: 0;
}}
QGroupBox {{
    border: none;
    background: transparent;
    margin: 0;
}}
QSplitter::handle {{ background: transparent; }}

/* Attachment list in the compose window (otherwise it takes the system's, possibly dark, colours) */
QListWidget {{
    background: {SURFACE};
    color: {TEXT};
    border: 1px solid {BORDER};
    border-radius: 8px;
    padding: 4px;
    outline: none;
}}
QListWidget::item {{
    color: {TEXT};
    padding: 3px 6px;
    border-radius: 6px;
}}
QListWidget::item:hover {{ background: {CREAM}; }}
QListWidget::item:selected {{
    background: {FLESH};
    color: {TEXT};
}}

/* Mail list */
QTableView, QTableWidget {{
    background: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: 12px;
    gridline-color: transparent;
    outline: none;
    selection-background-color: {FLESH};
    selection-color: {TEXT};
}}
QTableView::item, QTableWidget::item {{
    padding: 4px 8px;
    border-bottom: 1px solid #EFEDE3;
}}
QTableView::item:selected, QTableWidget::item:selected {{
    background: {FLESH};
    color: {TEXT};
}}
QHeaderView::section {{
    background: {SURFACE};
    color: {TEXT_MUTED};
    border: none;
    border-bottom: 1px solid {BORDER};
    padding: 8px;
    font-weight: bold;
    font-size: 12px;
}}
QTableCornerButton::section {{ background: {SURFACE}; border: none; }}

/* Reading pane */
QFrame#readingPane {{
    background: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: 12px;
}}
QLabel#mailSubject {{
    font-size: 18px;
    font-weight: bold;
    background: transparent;
}}
QLabel#mailMeta {{
    color: {TEXT_MUTED};
    background: transparent;
}}
QFrame#mailHeader {{
    background: #FAFBF3;
    border: none;
    border-bottom: 1px solid {BORDER};
    border-top-left-radius: 12px;
    border-top-right-radius: 12px;
}}

/* Scrollbars */
QScrollBar:vertical {{
    background: transparent;
    width: 10px;
    margin: 2px;
}}
QScrollBar::handle:vertical {{
    background: {FLESH_BORDER};
    border-radius: 4px;
    min-height: 30px;
}}
QScrollBar::handle:vertical:hover {{ background: {AVOCADO_HOVER}; }}
QScrollBar:horizontal {{
    background: transparent;
    height: 10px;
    margin: 2px;
}}
QScrollBar::handle:horizontal {{
    background: {FLESH_BORDER};
    border-radius: 4px;
    min-width: 30px;
}}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

/* Status bar */
QStatusBar {{
    background: {CREAM};
    color: {TEXT_MUTED};
    border-top: 1px solid {BORDER};
}}
QStatusBar QLabel {{ color: {TEXT_MUTED}; }}

/* Dialogs */
QLabel#dialogTitle {{
    font-size: 20px;
    font-weight: bold;
}}
QLabel#dialogSubtitle, QLabel#hint {{
    color: {TEXT_MUTED};
}}
QLabel#errorLabel {{
    color: {TOMATO};
    background: #FBEAE6;
    border-radius: 8px;
    padding: 8px 10px;
}}
QMessageBox QLabel {{ background: transparent; }}

/* Settings cards (spam filter dialog) */
QFrame#card {{
    background: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: 12px;
}}
QFrame#card QLabel {{ background: transparent; }}
QLabel#cardTitle {{
    font-size: 15px;
    font-weight: bold;
}}
QLabel#badge {{
    background: {FLESH};
    color: {AVOCADO_PRESSED};
    border: 1px solid {FLESH_BORDER};
    border-radius: 10px;
    padding: 2px 10px;
    font-weight: bold;
}}
QLabel#badge:disabled {{
    background: {CREAM};
    color: {TEXT_MUTED};
    border-color: {BORDER};
}}
QWidget#tabPage {{ background: transparent; }}

/* On/off switch: a checkable button */
QPushButton[toggle="true"] {{
    min-width: 46px;
    padding: 4px 12px;
    border-radius: 13px;
    color: {TEXT_MUTED};
    font-weight: bold;
}}
QPushButton[toggle="true"]:checked {{
    background: {AVOCADO};
    border-color: {AVOCADO};
    color: white;
}}
QPushButton[toggle="true"]:checked:hover {{ background: {AVOCADO_HOVER}; }}

/* Tabs, drawn as pills */
QTabWidget::pane {{
    border: none;
    background: transparent;
    top: 6px;
}}
QTabBar::tab {{
    background: {CREAM};
    color: {TEXT_MUTED};
    border: 1px solid {BORDER};
    border-radius: 14px;
    padding: 5px 14px;
    margin-right: 6px;
}}
QTabBar::tab:hover {{ border-color: {AVOCADO}; color: {TEXT}; }}
QTabBar::tab:selected {{
    background: {FLESH};
    border-color: {FLESH_BORDER};
    color: {AVOCADO_PRESSED};
    font-weight: bold;
}}

/* Sliders */
QSlider::groove:horizontal {{
    height: 6px;
    background: {BORDER};
    border-radius: 3px;
}}
QSlider::sub-page:horizontal {{
    background: {AVOCADO};
    border-radius: 3px;
}}
QSlider::handle:horizontal {{
    background: {SURFACE};
    border: 2px solid {AVOCADO};
    width: 14px;
    height: 14px;
    margin: -6px 0;
    border-radius: 9px;
}}
QSlider::handle:horizontal:hover {{ background: {FLESH}; }}
QSlider::sub-page:horizontal:disabled {{ background: {SIDEBAR_MUTED}; }}
QSlider::handle:horizontal:disabled {{ border-color: {SIDEBAR_MUTED}; }}
"""
