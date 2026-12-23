"""Colors, fonts, icons and the style sheet of the window. The same look on Mac and Windows."""
import sys
from pathlib import Path

from PySide6.QtCore import QByteArray, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QProxyStyle, QStyle

PAGE, SIDE, CARD = "#f7f6fa", "#efedf4", "#ffffff"
INK, MUTED, LINE = "#1f1b2d", "#6a6478", "#dedae7"
ACCENT, ACCENT_DARK, ACCENT_SOFT = "#5b3fc4", "#4a31a8", "#e6e0fa"
GREEN, AMBER, RED, BLUE, GREY = "#1b7a4b", "#955400", "#b3261e", "#345a9e", "#817b8e"
GREEN_SOFT, AMBER_SOFT, RED_SOFT = "#e5f4ec", "#fbefdc", "#fceae8"
NIGHT, NIGHT_FIELD, LILAC = "#1b1727", "#2b2539", "#c6b5ff"

# Simple line icons on a 24 x 24 grid.
ICONS = {
    "home": "M4 11 12 4l8 7v8a1 1 0 0 1-1 1h-4v-6H9v6H5a1 1 0 0 1-1-1z",
    "terminal": "M5 7l5 5-5 5M12 17h7",
    "sync": "M4 8h13l-3-3M20 16H7l3 3",
    "person": "M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4 20c.6-3.600 3.700-5.500 8-5.500s7.400 1.900 8 5.500",
    "people": "M9 11a3.500 3.500 0 1 0 0-7 3.500 3.500 0 0 0 0 7zM2.500 19c.5-3 3-4.700 6.500-4.700s6 1.700 6.500 4.700"
              "M16 4.500a3.500 3.500 0 0 1 0 6.200M18 14.700c2 .6 3.200 2 3.500 4.300",
    "folder": "M3 18V6a1 1 0 0 1 1-1h5l2 2.500h9a1 1 0 0 1 1 1V18a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1z",
    "key": "M8 19a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM11 12l8-8M16 7l3 3",
    "shield": "M12 3l8 3v5.500c0 4.500-3.200 7.800-8 9.500-4.800-1.700-8-5-8-9.500V6z",
    "chip": "M7 7h10v10H7zM10 3v4M14 3v4M10 17v4M14 17v4M3 10h4M3 14h4M17 10h4M17 14h4",
    "apps": "M4 4h6v6H4zM14 4h6v6h-6zM4 14h6v6H4zM14 14h6v6h-6z",
    "bolt": "M13 3 5 14h6l-1 7 8-11h-6z",
    "list": "M8 6h12M8 12h12M8 18h12M4 6h.01M4 12h.01M4 18h.01",
    "sliders": "M4 8h9M17 8h3M4 16h3M11 16h9M15 10a2 2 0 1 0 0-4 2 2 0 0 0 0 4zM9 18a2 2 0 1 0 0-4 2 2 0 0 0 0 4z",
    "search": "M11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14zM16 16l4 4",
    "exit": "M10 4H5v16h5M14 8l4 4-4 4M18 12H9",
    "right": "M9 6l6 6-6 6",
    "down": "M6 9l6 6 6-6",
    "check": "M5 12.500l4.500 4.500L19 7.500",
    "info": "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM12 11v5M12 7.800h.01",
}
GROUP_ICONS = {
    "My account": "person", "Users": "people", "Files": "folder", "Permissions": "key", "Security": "shield",
    "Devices (I/O)": "chip", "Process synchronization": "sync", "Apps": "apps", "Try to break it": "bolt",
    "Processes": "list", "Settings": "sliders",
}


def draw_icon(painter, name, rect, color, width=1.8):
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24"><path d="{ICONS[name]}" fill="none" '
           f'stroke="{color}" stroke-width="{width}" stroke-linecap="round" stroke-linejoin="round"/></svg>')
    QSvgRenderer(QByteArray(svg.encode())).render(painter, QRectF(rect))


def pixmap(name, color=INK, size=18, ratio=2):
    image = QPixmap(size * ratio, size * ratio)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    draw_icon(painter, name, QRectF(0, 0, size * ratio, size * ratio), color)
    painter.end()
    image.setDevicePixelRatio(ratio)
    return image


def icon(name, color=INK, disabled="#aaa5b5"):
    result = QIcon(pixmap(name, color))
    result.addPixmap(pixmap(name, disabled), QIcon.Mode.Disabled)
    return result


def font(size=13, bold=False, mono=False):
    """Sizes are in pixels, so that Mac and Windows show the same layout."""
    if mono:
        known = QFontDatabase.families()
        family = next((f for f in ("Menlo", "Cascadia Mono", "Consolas") if f in known), None)
        result = QFont(family) if family else QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
    else:
        result = QFont("Segoe UI") if sys.platform == "win32" else QFont(
            QFontDatabase.systemFont(QFontDatabase.SystemFont.GeneralFont))
    result.setPixelSize(size)
    result.setWeight(QFont.Weight.DemiBold if bold else QFont.Weight.Normal)
    return result


class Style(QProxyStyle):
    """Qt's own style, with a cursor that is easy to see and help that appears quickly."""

    def __init__(self):
        super().__init__("Fusion")

    def pixelMetric(self, metric, option=None, widget=None):
        if metric == QStyle.PixelMetric.PM_TextCursorWidth:
            return 2
        return super().pixelMetric(metric, option, widget)

    def styleHint(self, hint, option=None, widget=None, data=None):
        if hint == QStyle.StyleHint.SH_ToolTip_WakeUpDelay:
            return 150
        if hint == QStyle.StyleHint.SH_ComboBox_Popup:
            return 0                                # a list below the field, also on a Mac
        return super().styleHint(hint, option, widget, data)


def palette():
    result = QPalette()
    role = QPalette.ColorRole
    for name, color in ((role.Window, PAGE), (role.Base, CARD), (role.AlternateBase, "#faf9fc"), (role.Text, INK),
                        (role.WindowText, INK), (role.Button, CARD), (role.ButtonText, INK),
                        (role.Highlight, ACCENT), (role.HighlightedText, "#ffffff"),
                        (role.PlaceholderText, "#807a8d"), (role.ToolTipBase, NIGHT), (role.ToolTipText, "#ffffff")):
        result.setColor(name, QColor(color))
    return result


def apply(app):
    app.styleHints().setColorScheme(Qt.ColorScheme.Light)
    app.styleHints().setTabFocusBehavior(Qt.TabFocusBehavior.TabFocusAllControls)   # a Mac skips buttons
    app.team_style = Style()                        # keep it alive as long as the program
    app.setStyle(app.team_style)
    app.setPalette(palette())
    app.setFont(font(13))
    assets = Path(__file__).parent / "assets"
    app.setWindowIcon(QIcon(str(assets / "icon.png")))
    app.setStyleSheet(SHEET.replace("ASSETS", assets.as_posix()))


SHEET = f"""
QToolTip {{ background: {NIGHT}; color: white; border: 1px solid {NIGHT}; padding: 8px 10px; font-size: 13px; }}
QWidget#page, QStackedWidget#pages {{ background: {PAGE}; }}
QWidget#side {{ background: {SIDE}; border-right: 1px solid {LINE}; }}
QFrame#card {{ background: {CARD}; border: 1px solid {LINE}; border-radius: 12px; }}
QFrame#good {{ background: {GREEN_SOFT}; border-radius: 10px; }}
QFrame#bad {{ background: {RED_SOFT}; border-radius: 10px; }}
QFrame#night {{ background: {NIGHT}; border-radius: 12px; }}
QFrame#nightfield {{ background: {NIGHT_FIELD}; border: 2px solid {NIGHT_FIELD}; border-radius: 9px; }}
QFrame#nightfield[typing="true"] {{ border-color: {LILAC}; }}
QDialog {{ background: {CARD}; }}

QPushButton {{ background: {CARD}; color: {INK}; border: 1px solid #cfcada; border-radius: 8px;
               padding: 0 14px; min-height: 30px; }}
QPushButton:hover {{ background: #f3f0fa; border-color: #b9b0d0; }}
QPushButton:pressed {{ background: {ACCENT_SOFT}; }}
QPushButton:focus {{ border: 2px solid {ACCENT}; padding: 0 13px; min-height: 28px; }}
QPushButton:disabled {{ color: #a19bad; background: #f4f2f7; border-color: #e6e3ec; }}
QPushButton[tab="true"]:checked {{ background: {ACCENT_SOFT}; border-color: {ACCENT}; color: {ACCENT}; font-weight: 600; }}
QPushButton[small="true"] {{ min-height: 24px; padding: 0 9px; border-radius: 6px; }}
QPushButton[small="true"]:focus {{ min-height: 22px; padding: 0 8px; }}
QPushButton#primary {{ background: {ACCENT}; color: white; border: 2px solid {ACCENT}; font-weight: 600;
                       padding: 0 18px; min-height: 32px; }}
QPushButton#primary:hover, QPushButton#primary:pressed {{ background: {ACCENT_DARK}; border-color: {ACCENT_DARK}; }}
QPushButton#primary:focus {{ border-color: #b9a6f5; }}
QPushButton#primary:disabled {{ background: #c6bde6; border-color: #c6bde6; color: white; }}
QPushButton#danger {{ background: {RED}; color: white; border: 2px solid {RED}; font-weight: 600;
                      padding: 0 18px; min-height: 28px; }}
QPushButton#danger:focus {{ border-color: #f0a9a3; }}
QPushButton#link {{ background: transparent; border: none; color: {ACCENT}; padding: 0 6px; }}
QPushButton#link:hover {{ color: {ACCENT_DARK}; text-decoration: underline; }}
QPushButton#link:focus {{ border: 2px solid {ACCENT}; padding: 0 4px; }}

QLineEdit, QPlainTextEdit#field, QComboBox {{ background: {CARD}; color: {INK}; border: 1px solid #c2bccf;
    border-radius: 8px; padding: 1px 10px; min-height: 32px; selection-background-color: {ACCENT};
    selection-color: white; }}
QLineEdit:hover, QPlainTextEdit#field:hover, QComboBox:hover {{ border-color: #9a90b5; }}
QLineEdit:focus, QPlainTextEdit#field:focus, QComboBox:focus, QComboBox:on {{ border: 2px solid {ACCENT};
    padding: 0 9px; }}
QPlainTextEdit#field {{ padding: 5px 6px; }}
QPlainTextEdit#field:focus {{ padding: 4px 5px; }}
QLineEdit#search {{ background: {CARD}; border-color: {LINE}; padding-left: 4px; }}
QLineEdit#search:focus {{ border-color: {ACCENT}; padding-left: 3px; }}
QLineEdit#command {{ background: transparent; color: white; border: none; padding: 0; min-height: 34px;
                     selection-background-color: #6a55a8; }}
QComboBox::drop-down {{ border: none; width: 28px; }}
QComboBox::down-arrow {{ image: url("ASSETS/down.svg"); width: 14px; height: 14px; }}
QComboBox QAbstractItemView {{ background: {CARD}; border: 1px solid {LINE}; border-radius: 8px; padding: 4px;
                               outline: none; }}
QComboBox QAbstractItemView::item {{ min-height: 30px; padding: 0 8px; border-radius: 6px; color: {INK}; }}
QComboBox QAbstractItemView::item:hover, QComboBox QAbstractItemView::item:selected {{
    background: {ACCENT_SOFT}; color: {INK}; }}

QTreeWidget#menu {{ background: transparent; border: none; outline: none; }}
QTableWidget {{ background: transparent; border: none; outline: none; gridline-color: transparent;
                alternate-background-color: #faf9fc; }}
QTableWidget::item {{ padding: 0 5px; border: none; }}
QTableWidget::item:selected {{ background: {ACCENT_SOFT}; color: {INK}; }}
QTableWidget:focus {{ border: none; }}
QHeaderView {{ background: transparent; }}
QHeaderView::section {{ background: transparent; color: {MUTED}; border: none; border-bottom: 1px solid {LINE};
                        padding: 7px 8px; font-weight: 600; font-size: 12px; }}
QTextEdit#text {{ background: transparent; border: none; color: {INK}; selection-background-color: {ACCENT};
                  selection-color: white; }}
QScrollArea {{ background: transparent; border: none; }}
QAbstractScrollArea::corner {{ background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 11px; margin: 2px; }}
QScrollBar:horizontal {{ background: transparent; height: 11px; margin: 2px; }}
QScrollBar::handle {{ background: #c8c2d4; border-radius: 3px; }}
QScrollBar::handle:vertical {{ min-height: 32px; }}
QScrollBar::handle:horizontal {{ min-width: 32px; }}
QScrollBar::handle:hover {{ background: #a49cb6; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}
QFrame#night QScrollBar::handle {{ background: #4b4260; }}
QProgressBar {{ background: {ACCENT_SOFT}; border: none; border-radius: 3px; max-height: 6px; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 3px; }}
QSlider::groove:horizontal {{ background: #d5cfe2; height: 4px; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {ACCENT}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: white; border: 1px solid #b3abc6; width: 16px; margin: -7px 0;
                              border-radius: 8px; }}
QSlider::handle:horizontal:focus {{ border: 2px solid {ACCENT}; }}
"""
