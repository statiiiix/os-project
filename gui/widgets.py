"""Shared controls: labels, help icons, switches, dialogs and readable results."""
from PySide6.QtCore import QEvent, QPoint, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QListView, QProgressBar, QPushButton, QScrollArea, QTableWidget, QTableWidgetItem, QTextEdit,
    QToolTip, QVBoxLayout, QWidget,
)

from . import theme
from .glossary import cell, field_help, field_label, table
from .theme import ACCENT, GREEN, INK, MUTED, RED


def label(text="", size=13, color=INK, bold=False, wrap=False, mono=False):
    result = QLabel(text)
    result.setTextFormat(Qt.TextFormat.PlainText)       # text from files and users is never read as HTML
    result.setFont(theme.font(size, bold, mono))
    result.setStyleSheet(f"color: {color}; background: transparent;")
    result.setWordWrap(wrap)
    return result


def button(text, action=None, kind="", icon=None):
    """kind: "" (normal), "primary", "danger" or "link"."""
    result = QPushButton(text)
    result.setObjectName(kind)
    result.setAutoDefault(False)
    result.setCursor(Qt.CursorShape.PointingHandCursor)
    if icon:
        result.setIcon(theme.icon(icon, "#ffffff" if kind == "primary" else ACCENT if kind == "link" else INK))
    if action:
        result.clicked.connect(lambda: action())
    return result


def card(name="card"):
    frame = QFrame()
    frame.setObjectName(name)
    return frame


def rows(parent=None, margin=0, gap=8):
    layout = QVBoxLayout(parent)
    layout.setContentsMargins(margin, margin, margin, margin)
    layout.setSpacing(gap)
    return layout


def columns(parent=None, margin=0, gap=8):
    layout = QHBoxLayout(parent)
    layout.setContentsMargins(margin, margin, margin, margin)
    layout.setSpacing(gap)
    return layout


def empty(layout):
    """Remove everything from a layout."""
    while layout.count():
        item = layout.takeAt(0)
        if item.widget():
            item.widget().hide()
            item.widget().deleteLater()
        elif item.layout():
            empty(item.layout())


def tip(text):
    """Help text that wraps at a comfortable width."""
    safe = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace("\n", "<br>")
    return f'<div style="width: 300px;">{safe}</div>'


class HelpIcon(QLabel):
    """A small icon that explains something while the mouse or the keyboard focus is on it."""

    def __init__(self, text):
        super().__init__()
        self.help_text = text
        self.setFixedSize(22, 22)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setPixmap(theme.pixmap("info", "#7a7389", 16))
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setCursor(Qt.CursorShape.WhatsThisCursor)
        self.setAccessibleName("Help")
        self.setAccessibleDescription(text)
        self.setToolTip(tip(text))

    def _show(self):
        QToolTip.showText(self.mapToGlobal(QPoint(8, 18)), self.toolTip(), self)

    def mousePressEvent(self, event):
        self._show()

    def focusInEvent(self, event):
        self.setPixmap(theme.pixmap("info", ACCENT, 20))
        self._show()

    def focusOutEvent(self, event):
        self.setPixmap(theme.pixmap("info", "#7a7389", 16))
        QToolTip.hideText()


class Switch(QCheckBox):
    """An on/off switch."""

    def __init__(self, text="", on=False):
        super().__init__(text)
        self.setChecked(on)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def sizeHint(self):
        return QSize(44 + self.fontMetrics().horizontalAdvance(self.text()) + 2, 26)

    minimumSizeHint = sizeHint

    def hitButton(self, position):
        return self.rect().contains(position)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setOpacity(1 if self.isEnabled() else 0.45)
        track = QRectF(2, self.height() / 2 - 9, 32, 18)
        if self.hasFocus():
            painter.setPen(QPen(QColor("#b9a6f5"), 2))
            painter.drawRoundedRect(track.adjusted(-1, -1, 1, 1), 10, 10)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(ACCENT if self.isChecked() else "#aaa3b8"))
        painter.drawRoundedRect(track, 9, 9)
        painter.setBrush(QColor("#ffffff"))
        painter.drawEllipse(QRectF(track.right() - 16 if self.isChecked() else track.left() + 2, track.top() + 2, 14, 14))
        painter.setPen(QColor(INK))
        painter.drawText(self.rect().adjusted(42, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter, self.text())


class Choice(QComboBox):
    """A list to pick from, with a rounded menu."""

    def __init__(self, values=()):
        super().__init__()
        self.setView(QListView())
        popup = self.view().window()
        popup.setWindowFlags(Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint
                             | Qt.WindowType.NoDropShadowWindowHint)
        popup.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.addItems([str(value) for value in values])

    def wheelEvent(self, event):
        event.ignore()                              # scrolling a page must not change a setting


class Grid(QTableWidget):
    """A read-only table where one row can be selected. ``keys`` keeps the selection when rows change."""

    def __init__(self, headings, row_height=36):
        super().__init__(0, len(headings))
        self.keys, self._shown = [], []
        self.setHorizontalHeaderLabels(headings)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setAlternatingRowColors(True)
        self.setShowGrid(False)
        self.setTabKeyNavigation(False)             # Tab leaves the table
        self.setWordWrap(False)
        self.verticalHeader().hide()
        self.verticalHeader().setMinimumSectionSize(20)
        self.verticalHeader().setDefaultSectionSize(row_height)
        header = self.horizontalHeader()
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setHighlightSections(False)
        header.setMinimumSectionSize(36)

    def selected(self):
        row = self.currentRow()
        return self.keys[row] if 0 <= row < len(self.keys) and self.selectionModel().hasSelection() else None

    def select(self, key):
        self.selectRow(self.keys.index(key))

    def fill(self, wanted):
        """wanted: [(key, values, color), ...]. Only cells that changed are touched."""
        if wanted == self._shown:
            return
        chosen, keys = self.selected(), [row[0] for row in wanted]
        moved = keys != self.keys
        if moved:
            self.blockSignals(True)
            self.clearSelection()
            self.setCurrentCell(-1, -1)
            self.setRowCount(len(keys))
            self.keys, self._shown = keys, []
        for r, (key, values, color) in enumerate(wanted):
            if r < len(self._shown) and self._shown[r] == (key, values, color):
                continue
            for c, value in enumerate(values):
                item = self.item(r, c) or QTableWidgetItem()
                item.setText(str(value))
                item.setForeground(QColor(color))
                item.setToolTip(tip(str(value)) if len(str(value)) > 24 else "")
                if item.tableWidget() is None:
                    self.setItem(r, c, item)
        self._shown = list(wanted)
        if moved:
            if chosen in keys:
                self.select(chosen)
            self.blockSignals(False)
            if chosen not in keys and chosen is not None:
                self.itemSelectionChanged.emit()


class Dialog(QDialog):
    """A question in the middle of the window."""

    def __init__(self, parent, title, text, confirm, danger=False):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self.setFixedWidth(420)
        self.body = rows(self, 24, 10)
        self.body.addWidget(label(title, 17, bold=True, wrap=True))
        if text:
            self.body.addWidget(label(text, 13, MUTED, wrap=True))
        self.extra = rows()
        self.body.addLayout(self.extra)
        buttons = columns()
        buttons.addStretch()
        self.cancel_button = button("Cancel", self.reject)
        self.ok_button = button(confirm, self.accept, "danger" if danger else "primary")
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.ok_button)
        self.body.addSpacing(8)
        self.body.addLayout(buttons)


def confirm(parent, question, effect, action):
    """Ask before something is lost. Cancel has the keyboard, so Enter alone never deletes."""
    dialog = Dialog(parent, question, effect, action, danger=True)
    dialog.cancel_button.setDefault(True)
    dialog.cancel_button.setFocus()
    return dialog.exec() == QDialog.DialogCode.Accepted


def ask_password(parent, name):
    """The password, or None if the user cancels."""
    dialog = Dialog(parent, name, "It is hidden while you type.", "Continue")
    entry = QLineEdit()
    entry.setEchoMode(QLineEdit.EchoMode.Password)
    entry.setAccessibleName(name)
    dialog.extra.addWidget(entry)
    dialog.ok_button.setDefault(True)
    entry.returnPressed.connect(dialog.accept)
    entry.setFocus()
    return entry.text() if dialog.exec() == QDialog.DialogCode.Accepted else None


class ResultView(QWidget):
    """Shows what a service returned as a table, a list of facts or a message."""

    def __init__(self):
        super().__init__()
        self.box = rows(self, 0, 10)

    def clear(self, message=""):
        empty(self.box)
        if message:
            self.box.addWidget(label(message, 13, MUTED, wrap=True))
            self.box.addStretch()

    def busy(self, message):
        """Show that a service is still working."""
        self.clear()
        self.box.addWidget(label(message, 13, MUTED, wrap=True))
        bar = QProgressBar()
        bar.setRange(0, 0)
        bar.setTextVisible(False)
        bar.setFixedWidth(260)
        self.box.addWidget(bar)
        self.box.addStretch()

    def _banner(self, kind, title, color, text=""):
        frame = card(kind)
        inside = rows(frame, 14, 4)
        for line in (label(title, 14, color, True, True), label(text, 13, wrap=True) if text else None):
            if line:
                line.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                inside.addWidget(line)
        self.box.addWidget(frame)
        self.box.addStretch()

    def error(self, message):
        self.clear()
        self._banner("bad", "That did not work", RED, message)

    def show_result(self, result, message=True):
        """``message`` is False for text the user asked to read, such as a file."""
        self.clear()
        if isinstance(result, dict) and result:
            self.box.addWidget(self._scroll(self._facts(result)))
        elif isinstance(result, (list, tuple)) and result and all(isinstance(r, dict) for r in result):
            self._table(result)
        elif isinstance(result, (list, tuple, dict)):
            self._text("\n".join(map(str, result)) or "Nothing to show.")
        elif message and "\n" not in str(result):
            self._banner("good", "Done." if result is None else str(result), GREEN)
        else:
            self._text(str(result))

    def _scroll(self, widget):
        area = QScrollArea()
        area.setWidgetResizable(True)
        inside = QWidget()
        inside.setObjectName("page")
        layout = rows(inside)
        layout.addWidget(widget)
        layout.addStretch()
        area.setWidget(inside)
        return area

    def _text(self, text):
        frame = card()
        box = QTextEdit()
        box.setObjectName("text")
        box.setFont(theme.font(13, mono=True))
        box.setReadOnly(True)
        box.setPlainText(text or "This is empty.")
        box.setAccessibleName("Result")
        rows(frame, 10).addWidget(box)
        self.box.addWidget(frame)

    def _facts(self, record):
        frame = card()
        grid = QGridLayout(frame)
        grid.setContentsMargins(18, 14, 18, 14)
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(8)
        facts = [(key, value) for key, value in record.items() if value not in (None, "")]
        height = len(facts) if len(facts) <= 6 else (len(facts) + 1) // 2
        top = Qt.AlignmentFlag.AlignTop
        for i, (key, value) in enumerate(facts):
            row, left = i % height, (i // height) * 3
            name = label(field_label(key), 13, MUTED)
            name.setMinimumHeight(22)               # as high as the help icon
            grid.addWidget(name, row, left, top)
            if field_help(key):
                grid.addWidget(HelpIcon(field_help(key)), row, left + 1, top)
            text = label(cell(key, value), 13, bold=True, wrap=True)
            text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            text.setMinimumHeight(22)
            grid.addWidget(text, row, left + 2, top)
            grid.setColumnStretch(left + 2, 1)
        return frame

    def _table(self, records):
        keys, values = table(records)
        count = f"{len(values)} result" + ("" if len(values) == 1 else "s")
        self.box.addWidget(label(f"{count}. Select a row to see its details and what they mean.", 12, MUTED))
        frame = card()
        grid = Grid([field_label(key) for key in keys])
        grid.setAccessibleName("Results")
        for i, key in enumerate(keys):
            if field_help(key):
                grid.horizontalHeaderItem(i).setToolTip(tip(field_help(key)))
        grid.fill([(i, tuple(row), INK) for i, row in enumerate(values)])
        grid.resizeColumnsToContents()
        for i in range(len(keys)):
            grid.setColumnWidth(i, min(grid.columnWidth(i) + 16, 360))
        grid.horizontalHeader().setSectionResizeMode(len(keys) - 1, QHeaderView.ResizeMode.Stretch
                                                     if len(keys) < 6 else QHeaderView.ResizeMode.Interactive)
        rows(frame, 6).addWidget(grid)
        self.box.addWidget(frame, 1)
        detail = rows()
        self.box.addLayout(detail)

        def details():
            empty(detail)
            if grid.selected() is not None:
                detail.addWidget(self._facts(records[grid.selected()]))

        grid.itemSelectionChanged.connect(details)


class Watch(QWidget):
    """Marks a frame while the text field inside it has the keyboard."""

    def __init__(self, field, frame):
        super().__init__(frame)
        self.hide()
        self.frame = frame
        field.installEventFilter(self)

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Type.FocusIn, QEvent.Type.FocusOut):
            self.frame.setProperty("typing", event.type() == QEvent.Type.FocusIn)
            self.frame.style().unpolish(self.frame)
            self.frame.style().polish(self.frame)
        return False
