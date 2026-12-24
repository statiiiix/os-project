"""The window of Team OS: sign-in, home, one form for each service, a terminal, and screens of the services."""
import math
import re
import sys
from concurrent.futures import ThreadPoolExecutor
from time import strftime

from PySide6.QtCore import QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QKeySequence, QPainter, QPen, QPolygonF, QShortcut, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (
    QAbstractButton, QApplication, QGridLayout, QLineEdit, QPlainTextEdit, QScrollArea, QSizePolicy, QStackedWidget,
    QStyledItemDelegate, QTextEdit, QTreeWidget, QTreeWidgetItem, QWidget,
)

from . import theme
from .catalog import OPEN_AT_ONCE, OPEN_AT_ONCE_ADMIN
from .core import secret
from .dashboard import Dashboard
from .glossary import field_help, field_label
from .theme import ACCENT, ACCENT_SOFT, INK, LILAC, LINE, MUTED, RED
from .widgets import (
    Choice, HelpIcon, ResultView, Switch, Watch, ask_password, button, card, columns, confirm, empty, label, rows,
)

READ_ONLY = {"ls", "cat", "stat"}       # results that are text to read, not a message that something was done
BUSY_AFTER = 200                        # ms before a running service shows that it is working
KEY = Qt.ItemDataRole.UserRole          # the page of a menu row: "home", "terminal", an app, "group:..." or a command
ICON = KEY + 1


def draw_symbol(painter, name, rect, color):
    """An icon of the theme, or a character that a service chose for its screen."""
    if name in theme.ICONS:
        theme.draw_icon(painter, name, rect, color)
    else:
        painter.setFont(theme.font(int(rect.height() * 0.8), True))
        painter.setPen(QColor(color))
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, name)


class SignInPage(QWidget):
    """The only page with the Team OS wave, drawn once behind the card."""

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor(theme.PAGE))
        w, h = self.width(), self.height()
        for row in range(28):
            v = row / 27
            line = QPolygonF()
            for col in range(81):
                u = col / 80
                line.append(QPointF(w * (1.1 * u - 0.05), h * (0.70 + 0.10 * math.sin(6.2 * u - 2.5 * v)
                                                               + 0.07 * math.cos(4.8 * u + 3.5 * v) + 0.16 * (v - 0.5))))
            painter.setPen(QPen(QColor(91 + int(80 * v), 63 + int(90 * v), 196 + int(45 * v), 70), 1.2))
            painter.drawPolyline(line)


class Tile(QAbstractButton):
    """A large button on the home page."""

    def __init__(self, icon, title, text, color=ACCENT, action=None):
        super().__init__()
        self.icon_name, self.detail, self.color = icon, text, color
        self.setText(title)
        self.setAccessibleDescription(text)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.clicked.connect(lambda: action())

    def sizeHint(self):
        return QSize(230, 78)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        focus = self.hasFocus()
        painter.setPen(QPen(QColor(ACCENT if focus else "#b9b0d0" if self.underMouse() else LINE), 2 if focus else 1))
        painter.setBrush(QColor(ACCENT_SOFT if self.isDown() else theme.CARD))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 12, 12)
        square = QRectF(15, 20, 38, 38)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(self.color))
        painter.drawRoundedRect(square, 10, 10)
        draw_symbol(painter, self.icon_name, square.adjusted(9, 9, -9, -9), "#ffffff")
        for text, font, color, top in ((self.text(), theme.font(14, True), INK, 18),
                                       (self.detail, theme.font(12), MUTED, 39)):
            painter.setFont(font)
            painter.setPen(QColor(color))
            box = QRect(66, top, self.width() - 80, 22)
            painter.drawText(box, Qt.AlignmentFlag.AlignVCenter, painter.fontMetrics().elidedText(
                text, Qt.TextElideMode.ElideRight, box.width()))


class MenuRow(QStyledItemDelegate):
    """Draws one row of the menu."""

    def sizeHint(self, option, index):
        return QSize(100, 32 if index.parent().isValid() else 36)

    def paint(self, painter, option, index):
        menu = self.parent()
        item = menu.itemFromIndex(index)
        key, child, group = item.data(0, KEY), index.parent().isValid(), item.data(0, KEY).startswith("group:")
        active = key == menu.active
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = QRectF(0, option.rect.top() + 1, menu.viewport().width() - 2, option.rect.height() - 2).adjusted(1, 0, 0, 0)
        if active or menu.hovered == key:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(ACCENT if active else "#e2ddee"))
            painter.drawRoundedRect(box, 8, 8)
        if menu.hasFocus() and menu.currentItem() is item:
            painter.setPen(QPen(QColor("#b9a6f5" if active else ACCENT), 2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(box.adjusted(1, 1, -1, -1), 7, 7)
        color = "#ffffff" if active else INK
        if not child:
            draw_symbol(painter, item.data(0, ICON), QRectF(box.left() + 9, box.center().y() - 9, 18, 18),
                        "#ffffff" if active else ACCENT)
        if group:
            theme.draw_icon(painter, "down" if item.isExpanded() else "right",
                            QRectF(box.right() - 23, box.center().y() - 7, 14, 14), MUTED, 2.2)
        painter.setFont(theme.font(13, not child))
        painter.setPen(QColor(color))
        space = box.adjusted(36, 0, -28 if group else -6, 0).toRect()
        painter.drawText(space, Qt.AlignmentFlag.AlignVCenter, painter.fontMetrics().elidedText(
            item.text(0), Qt.TextElideMode.ElideRight, space.width()))
        painter.restore()


class Menu(QTreeWidget):
    """Pages and services. ``opened(page, move)``: ``move`` is True when the keyboard should go to the page."""
    opened = Signal(str, bool)

    def __init__(self):
        super().__init__()
        self.active, self.hovered = "", ""
        self.setObjectName("menu")
        self.setAccessibleName("Menu")
        self.setHeaderHidden(True)
        self.setRootIsDecorated(False)
        self.setIndentation(0)
        self.setExpandsOnDoubleClick(False)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollMode(self.ScrollMode.ScrollPerPixel)
        self.setItemDelegate(MenuRow(self))
        self.setMouseTracking(True)
        self.itemEntered.connect(lambda item: self._hover(item.data(0, KEY)))
        self.currentItemChanged.connect(lambda item, old: item and self._open(item, False))
        self.itemClicked.connect(lambda item: self._press(item))

    def add(self, text, key, icon="", parent=None, words=""):
        item = QTreeWidgetItem(parent or self, [text])
        item.setData(0, KEY, key)
        item.setData(0, ICON, icon)
        item.words = f"{text} {words}".lower()
        return item

    def items(self):
        """Every row, from top to bottom."""
        for i in range(self.topLevelItemCount()):
            top = self.topLevelItem(i)
            yield top
            for j in range(top.childCount()):
                yield top.child(j)

    def find(self, key):
        return next((item for item in self.items() if item.data(0, KEY) == key), None)

    def mark(self, key):
        """Highlight a page that was opened in another way."""
        self.active = key
        item = self.find(key)
        if item is not None and self.currentItem() is not item:
            self.blockSignals(True)
            if item.parent():
                item.parent().setExpanded(True)
            self.setCurrentItem(item)
            self.blockSignals(False)
        self.viewport().update()

    def search(self, text):
        """Only show rows with this text. Returns the first page that matches."""
        words, first = text.lower().split(), None
        for i in range(self.topLevelItemCount()):
            top = self.topLevelItem(i)
            whole = all(word in top.words for word in words)
            found = []
            for j in range(top.childCount()):
                child = top.child(j)
                child.setHidden(not (whole or all(word in child.words for word in words)))
                if not child.isHidden():
                    found.append(child)
            top.setHidden(not (whole or found))
            if top.childCount():
                here = self.active in [top.child(j).data(0, KEY) for j in range(top.childCount())]
                top.setExpanded(bool(words and found) or (not words and here))
            if first is None and not top.isHidden():
                first = found[0] if found else top if not top.childCount() else None
        return first if words else None

    def _hover(self, key):
        self.hovered = key
        self.viewport().update()

    def _open(self, item, move):
        if not item.data(0, KEY).startswith("group:"):
            self.opened.emit(item.data(0, KEY), move)

    def _press(self, item):
        if item.data(0, KEY).startswith("group:"):
            item.setExpanded(not item.isExpanded())
        else:
            self._open(item, True)

    def leaveEvent(self, event):
        self._hover("")

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.currentItem():
            self._press(self.currentItem())
        else:
            super().keyPressEvent(event)


class CommandLine(QLineEdit):
    """The terminal's input. The up and down arrows bring back earlier commands."""

    def __init__(self):
        super().__init__()
        self.earlier, self.place = [], 0

    def remember(self, text):
        self.earlier.append(text)
        self.place = len(self.earlier)

    def keyPressEvent(self, event):
        step = {Qt.Key.Key_Up: -1, Qt.Key.Key_Down: 1}.get(event.key())
        if step is None:
            super().keyPressEvent(event)
        elif self.earlier:
            self.place = max(0, min(self.place + step, len(self.earlier)))
            self.setText(self.earlier[self.place] if self.place < len(self.earlier) else "")


class Window(QWidget):
    _done = Signal(object, object)          # (what to do with a result, the result), from the thread of the services

    def __init__(self, console, title):
        super().__init__()
        self.console, self.demo = console, title.endswith("(demo)")
        self.setObjectName("page")
        self.setWindowTitle(title)
        self.setMinimumSize(900, 560)
        self.jobs = ThreadPoolExecutor(max_workers=1)   # services run here, one at a time and in order
        self.pending = 0
        self.active = "login"           # the service of the open form
        self.view = "login"             # the open page
        self.form_id = 0                # changes with every form, so that a late result is not shown on another one
        self.waiting = None             # the form_id of the form that is running now
        self.entries, self.screens = {}, {}
        self.first_field = self.action_button = self.today = self.dashboard = None
        self._done.connect(self._finish)

        self.outer = QStackedWidget()
        columns(self, 0, 0).addWidget(self.outer)
        self.outer.addWidget(self._build_sign_in())
        shell = QWidget()
        beside = columns(shell, 0, 0)
        self.side = self._build_side()
        beside.addWidget(self.side)
        self.pages = QStackedWidget()
        self.pages.setObjectName("pages")
        beside.addWidget(self.pages, 1)
        self.outer.addWidget(shell)
        self.home = QScrollArea()
        self.home.setWidgetResizable(True)
        self.service = self._build_service()
        self.terminal = self._build_terminal()
        for page in (self.home, self.service, self.terminal):
            self.pages.addWidget(page)

        for keys, action in (("F11", self.toggle_fullscreen), ("Esc", self.showNormalAgain),
                             (QKeySequence.StandardKey.Find, self.search.setFocus)):
            QShortcut(QKeySequence(keys), self, activated=action)
        self.clock = QTimer(self, interval=5000)
        self.clock.timeout.connect(self._tick)
        self.clock.start()
        self.refresh_session()

    # -------------------------------------------------------------- layout ---
    def _build_sign_in(self):
        page = SignInPage()
        layout = rows(page)
        box = card()
        box.setFixedWidth(380)
        inside = rows(box, 30, 8)
        inside.addWidget(label("Team OS", 26, bold=True))
        inside.addWidget(label("Sign in to your account.", 14, MUTED))
        inside.addSpacing(8)
        self.username, self.password = QLineEdit(), QLineEdit()
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        for name, field in (("Username", self.username), ("Password", self.password)):
            inside.addWidget(label(name, 13, bold=True))
            field.setAccessibleName(name)
            inside.addWidget(field)
            inside.addSpacing(4)
        self.username.returnPressed.connect(self.password.setFocus)
        self.password.returnPressed.connect(self.sign_in)
        self.problem = label("", 13, RED, wrap=True)
        self.problem.hide()
        inside.addWidget(self.problem)
        self.sign_in_button = button("Sign in", self.sign_in, "primary")
        inside.addWidget(self.sign_in_button)
        if self.demo:
            inside.addWidget(label("Demo account:  admin  /  demo", 12, MUTED))
        inside.addWidget(button("Use the terminal instead", lambda: self.open_page("terminal"), "link"),
                         alignment=Qt.AlignmentFlag.AlignHCenter)
        layout.addStretch(2)
        layout.addWidget(box, alignment=Qt.AlignmentFlag.AlignHCenter)
        layout.addStretch(3)
        return page

    def _build_side(self):
        side = QWidget()
        side.setObjectName("side")
        side.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        side.setFixedWidth(248)
        layout = rows(side, 12, 10)
        name = label("Team OS", 18, bold=True)
        name.setContentsMargins(8, 6, 0, 0)
        layout.addWidget(name)
        if self.demo:
            demo = label("Demo environment", 12, MUTED)
            demo.setContentsMargins(8, 0, 0, 0)
            layout.addWidget(demo)
        self.search = QLineEdit()
        self.search.setObjectName("search")
        self.search.setPlaceholderText("Search services")
        self.search.setAccessibleName("Search services")
        self.search.setClearButtonEnabled(True)
        self.search.addAction(theme.icon("search", MUTED), QLineEdit.ActionPosition.LeadingPosition)
        layout.addWidget(self.search)
        self.menu = Menu()
        self.nothing = label("No service matches.", 13, MUTED)
        self.nothing.setContentsMargins(8, 0, 0, 0)
        self.nothing.hide()
        layout.addWidget(self.nothing)
        layout.addWidget(self.menu, 1)
        self.search.textChanged.connect(self._search)
        self.search.returnPressed.connect(self._open_match)
        self.menu.opened.connect(self.open_page)
        account = columns(gap=8)
        words = rows(gap=0)
        self.account_name, self.account_role = label("", 13, bold=True), label("", 12, MUTED)
        words.addWidget(self.account_name)
        words.addWidget(self.account_role)
        account.addSpacing(8)
        account.addLayout(words, 1)
        account.addWidget(button("Sign out", self.sign_out))
        layout.addLayout(account)
        return side

    def _build_service(self):
        page = QWidget()
        page.setObjectName("page")
        layout = rows(page, 28, 0)
        self.to_dashboard = button("Back to Dashboard", lambda: self.open_page("dashboard"), "link")
        layout.addWidget(self.to_dashboard, alignment=Qt.AlignmentFlag.AlignLeft)
        self.headline, self.about = label("", 24, bold=True), label("", 14, MUTED, wrap=True)
        layout.addWidget(self.headline)
        layout.addSpacing(4)
        layout.addWidget(self.about)
        layout.addSpacing(16)
        self.form_place = rows()
        layout.addLayout(self.form_place)
        layout.addSpacing(18)
        self.result_view = ResultView()
        layout.addWidget(self.result_view, 1)
        layout.addSpacing(10)
        self.hint = label("", 12, MUTED)
        self.hint.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self.hint)
        return page

    def _build_terminal(self):
        page = QWidget()
        page.setObjectName("page")
        layout = rows(page, 28, 10)
        self.back = button("Back to sign in", lambda: self.open_page("login"), "link")
        layout.addWidget(self.back, alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(label("Terminal", 24, bold=True))
        layout.addWidget(label("Type help to list every command, or help and a command to have it explained.", 14, MUTED))
        box = card("night")
        inside = rows(box, 14, 10)
        self.output = QTextEdit()
        self.output.setObjectName("text")
        self.output.setReadOnly(True)
        self.output.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.output.setAccessibleName("Terminal output")
        inside.addWidget(self.output, 1)
        field = card("nightfield")
        beside = columns(field, 0, 10)
        beside.setContentsMargins(12, 3, 5, 3)
        beside.addWidget(label("❯", 16, LILAC, True))
        self.line = CommandLine()
        self.line.setObjectName("command")
        self.line.setFont(theme.font(14, mono=True))
        self.line.setPlaceholderText("Type a command")
        self.line.setAccessibleName("Command")
        self.line.returnPressed.connect(self.submit)
        beside.addWidget(self.line, 1)
        beside.addWidget(button("Run", self.submit, "primary"))
        Watch(self.line, field)
        inside.addWidget(field)
        layout.addWidget(box, 1)
        return page

    def _build_home(self):
        page = QWidget()
        page.setObjectName("page")
        layout = rows(page, 28, 12)
        layout.addWidget(label(f"Welcome, {self.console.username}", 26, bold=True))
        self.today = label("", 14, MUTED)
        layout.addWidget(self.today)
        layout.addSpacing(8)
        apps = [("terminal", "Terminal", "Control everything with commands", "#3a3450",
                 lambda: self.open_page("terminal"))]
        if self.console.panels:
            apps.insert(0, ("list", "Dashboard", "See what the system is doing now", "#1f6f8b",
                            lambda: self.open_page("dashboard")))
        apps += [(icon, name, "Open this app", color, lambda n=name: self.open_page(n))
                 for name, (icon, color, build) in self.console.apps.items()]
        services = [(theme.GROUP_ICONS.get(group, "apps"), group, ", ".join(map(self.console.title, names)), ACCENT,
                     lambda first=names[0]: self.open_page(first)) for group, names in self.groups()]
        grid = QGridLayout()
        grid.setSpacing(12)
        for heading, tiles in (("Tools", apps), ("Services", services)):
            title = label(heading, 15, bold=True)
            title.setContentsMargins(0, 8, 0, 0)
            top = grid.rowCount()
            grid.addWidget(title, top, 0, 1, 3)
            for i, tile in enumerate(tiles):
                grid.addWidget(Tile(*tile), top + 1 + i // 3, i % 3)
        for i in range(3):
            grid.setColumnStretch(i, 1)
        layout.addLayout(grid)
        layout.addStretch()
        self.home.setWidget(page)
        self._tick()

    def groups(self):
        """The services with a form. Those of an app are in the app, and signing out has its own button."""
        return self.console.grouped(name for name in self.console.available_commands()
                                    if name not in self.console.app_commands and name != "logout")

    # ------------------------------------------------------------- session ---
    def refresh_session(self):
        console, signed_in = self.console, self.console.session_id is not None
        self.close_screens()
        self.problem.hide()
        self.password.clear()
        self.output.clear()
        self.line.clear()
        self.line.earlier.clear()
        self.line.place = 0
        self.menu.blockSignals(True)
        self.search.clear()
        self.menu.clear()
        self.menu.active = ""
        if signed_in:
            self.menu.add("Home", "home", "home")
            if console.panels:
                self.menu.add("Dashboard", "dashboard", "list", words=" ".join(console.panels) + " what's happening")
            self.menu.add("Terminal", "terminal", "terminal", words="command line")
            for name, (icon, color, build) in console.apps.items():
                self.menu.add(name, name, icon, words=" ".join(
                    f"{c} {console.title(c)}" for c, app in console.app_commands.items() if app == name))
            for group, names in self.groups():
                parent = self.menu.add(group, f"group:{group}", theme.GROUP_ICONS.get(group, "apps"))
                for name in names:
                    self.menu.add(console.title(name), name, parent=parent, words=name)
            self.account_name.setText(console.username)
            self._build_home()
        self.menu.blockSignals(False)
        self._show_status()
        self.active = "login"
        self.open_page("home" if signed_in else "login")

    def close_screens(self):
        if self.dashboard is not None:
            self.dashboard.close()
            self.pages.removeWidget(self.dashboard)
            self.dashboard.deleteLater()
            self.dashboard = None
        while self.screens:
            screen = self.screens.popitem()[1]
            area = screen.parentWidget().parentWidget()
            screen.close()                              # so that it can stop its work
            self.pages.removeWidget(area)
            area.deleteLater()

    def sign_in(self):
        name, password = self.username.text().strip(), self.password.text()
        if not self.sign_in_button.isEnabled():
            return
        if not name or not password:
            self._sign_in_failed("Please fill in your username and password.")
            return
        self.password.clear()
        self.sign_in_button.setEnabled(False)
        self.problem.hide()
        self.run("login", lambda: self.console.invoke("login", {"username": name, "password": password}))

    def _sign_in_failed(self, text):
        self.problem.setText(text)
        self.problem.show()
        (self.password if self.username.text().strip() else self.username).setFocus()

    def sign_out(self):
        self.run("logout", lambda: self.console.invoke("logout", {}))

    def _show_status(self, working=False):
        self.account_role.setText("Working…" if working else (self.console.role or "").capitalize())

    def _tick(self):
        if self.today is not None:                      # there is a home page
            self.today.setText(strftime("%A %d %B, %H:%M"))

    # --------------------------------------------------------------- pages ---
    def open_page(self, page, move=True):
        """Show a page. ``move`` also gives it the keyboard."""
        signed_in = self.console.session_id is not None
        if page in self.console.app_commands:
            page = self.console.app_commands[page]
        if page == self.view and page != "login":
            if move:
                self._focus_page()
            return
        self.view = page
        self.menu.mark(page)
        if page == "login":
            self.outer.setCurrentIndex(0)
            (self.password if self.username.text() else self.username).setFocus()
            return
        self.outer.setCurrentIndex(1)
        self.side.setVisible(signed_in)
        self.back.setVisible(not signed_in)
        if page == "home":
            self.pages.setCurrentWidget(self.home)
            self._tick()
        elif page == "terminal":
            self.pages.setCurrentWidget(self.terminal)
        elif page == "dashboard":
            if self.dashboard is None:
                self.dashboard = Dashboard(self.console, self.jobs, self.panel_action)
                self.pages.addWidget(self.dashboard)
            self.pages.setCurrentWidget(self.dashboard)
        elif page in self.console.apps:
            if page not in self.screens:
                self.screens[page] = self.console.apps[page][2](None)
                area = QScrollArea()                    # for a window that is smaller than the screen
                area.setWidgetResizable(True)
                area.setWidget(self.screens[page])
                self.pages.addWidget(area)
            self.pages.setCurrentWidget(self.screens[page].parentWidget().parentWidget())
        else:
            self.to_dashboard.hide()
            self._show_form(page)
            self.pages.setCurrentWidget(self.service)
        if move:
            self._focus_page()

    def _focus_page(self):
        if self.view == "terminal":
            self.line.setFocus()
        elif self.view == "home":
            self.menu.setFocus()
        elif self.view == "dashboard":
            self.dashboard.tabs.checkedButton().setFocus()
        elif self.view in self.screens:
            self.screens[self.view].setFocus()
            self.screens[self.view].focusNextChild()
        else:
            (self.first_field or self.action_button).setFocus()

    def _search(self, text):
        self.menu.search(text)
        self.nothing.setVisible(bool(text.split()) and all(item.isHidden() for item in self.menu.items()
                                                           if item.parent() is None))

    def _open_match(self):
        match = self.menu.search(self.search.text())
        if match is not None:
            page = match.data(0, KEY)
            self.search.clear()
            self.open_page(page)

    def _field(self, name, field):
        """The control for one setting: (widget, how to read it, whether it is short)."""
        start = "" if field.default is field.empty else str(field.default)
        choices = self.console.choices(name, field.name)
        if field.annotation in (bool, "bool"):
            widget = Switch("Yes", start.lower() == "true")
            return widget, lambda: "true" if widget.isChecked() else "false", True
        if choices:
            widget = Choice(choices)
            widget.setCurrentText(start or str(choices[0]))
            return widget, widget.currentText, True
        if field.name == "text":
            widget = QPlainTextEdit(start)
            widget.setObjectName("field")
            widget.setTabChangesFocus(True)
            widget.setCursorWidth(2)
            widget.setFixedHeight(110)
            return widget, widget.toPlainText, False
        widget = QLineEdit(start)
        example = re.search(r"Example: (\S+?)\.?$", field_help(field.name))
        if example:
            widget.setPlaceholderText(f"For example {example[1]}")
        if secret(field):
            widget.setEchoMode(QLineEdit.EchoMode.Password)
        widget.returnPressed.connect(self.run_form)
        return widget, widget.text, field.annotation in (int, "int", float, "float")

    def _show_form(self, name):
        self.active = name
        self.form_id += 1
        self.entries, self.first_field = {}, None
        console = self.console
        self.headline.setText(console.title(name))
        self.about.setText(console.about(name))
        self.hint.setText(f"In the terminal, type:  {console.usage(name)}")
        empty(self.form_place)
        form = QWidget()
        self.form = rows(form)
        short_row = None
        for field in console.commands[name].fields:
            widget, read, short = self._field(name, field)
            widget.setAccessibleName(field_label(field.name))
            box = QWidget()
            box.setFixedWidth(170) if short else box.setMaximumWidth(620)
            inside = rows(box, 0, 4)
            caption = columns(gap=4)
            caption.addWidget(label(field_label(field.name), 13, bold=True))
            if field_help(field.name):
                caption.addWidget(HelpIcon(field_help(field.name)))
            caption.addStretch()
            inside.addLayout(caption)
            inside.addWidget(widget)
            if short:                                   # short settings share a row
                if short_row is None or short_row.count() == 4:
                    short_row = columns(gap=16)
                    self.form.addLayout(short_row)
                short_row.addWidget(box, 0, Qt.AlignmentFlag.AlignTop)
            else:
                short_row = None
                self.form.addWidget(box)
            self.entries[field.name] = (widget, read)
            self.first_field = self.first_field or widget
        for i in range(self.form.count()):
            if self.form.itemAt(i).layout():
                self.form.itemAt(i).layout().addStretch()
        listed = name in OPEN_AT_ONCE | OPEN_AT_ONCE_ADMIN
        self.action_button = button("Refresh" if listed else console.title(name), self.run_form, "primary")
        self.form.addSpacing(6)
        self.form.addWidget(self.action_button, alignment=Qt.AlignmentFlag.AlignLeft)
        self.form_place.addWidget(form)
        form.show()                                     # now, so that it can get the keyboard
        at_once = name in OPEN_AT_ONCE or (name in OPEN_AT_ONCE_ADMIN and console.role == "admin")
        self.result_view.clear("" if at_once else "The result will appear here.")
        if at_once:
            self.run_form()

    # ------------------------------------------------------------ services ---
    def run(self, name, action, form_used=None):
        """Run a service on another thread, so that the window keeps responding."""
        console = self.console

        def work():
            before = console.session_id
            console.result = None
            try:
                text, error = action(), None
            except Exception as exc:
                text, error = "", str(exc) or type(exc).__name__
            self._done.emit((name, form_used, job), (text, error, console.result, before != console.session_id))

        def show_busy():
            if job["running"]:
                self._show_status(working=True)
                if self._on_page(form_used):
                    job["focus"] = self.action_button.hasFocus()
                    self.action_button.setEnabled(False)
                    self.result_view.busy("Working… If you leave this page, the result will be in the Terminal.")

        job = {"running": True, "focus": False}
        self.pending += 1
        self.jobs.submit(work)
        QTimer.singleShot(BUSY_AFTER, self, show_busy)

    def panel_action(self, name, values):
        """A button in a row of the dashboard. If settings are missing, or there is text to read, open the form."""
        fields = self.console.commands[name].fields
        complete = all(field.name in values or field.default is not field.empty for field in fields)
        if complete and name not in READ_ONLY:
            asked = self.console.confirmation(name, values)
            if not asked or confirm(self, *asked, self.console.title(name)):
                self.run(name, lambda: self.console.invoke(name, {key: str(v) for key, v in values.items()}),
                         "dashboard")
            return
        self.open_page(name)
        self.to_dashboard.show()
        for key, value in values.items():
            widget = self.entries[key][0]
            if isinstance(widget, Choice):
                widget.setCurrentText(str(value))
            elif isinstance(widget, QLineEdit):
                widget.setText(str(value))
        if complete:
            self.run_form()
        else:
            next(self.entries[f.name][0] for f in fields if f.name not in values).setFocus()

    def _on_page(self, form_used):
        return form_used is not None and form_used == self.form_id and self.view == self.active

    def _finish(self, call, outcome):
        (name, form_used, job), (text, error, result, new_session) = call, outcome
        job["running"] = False
        self.pending -= 1
        self._show_status()
        self.sign_in_button.setEnabled(True)
        if self.waiting is not None and self.waiting == form_used:
            self.waiting = None
            if form_used == self.form_id:
                self.action_button.setEnabled(True)
                if job["focus"]:
                    self.action_button.setFocus()
        if new_session:
            self.refresh_session()
        if self.view == "login" and error is not None:
            self._sign_in_failed(error)
            return
        self.write_terminal(name, text if error is None else error, failed=error is not None)
        if form_used == "dashboard" and self.dashboard is not None:
            self.dashboard.say(error or text, failed=error is not None)
            self.dashboard.refresh()
        if self._on_page(form_used):
            if error is not None:
                self.result_view.error(error)
            else:
                self.result_view.show_result(result, message=name not in READ_ONLY)

    def run_form(self):
        if self.waiting == self.form_id:                # it is already running
            return
        name = self.active
        fields = self.console.commands[name].fields
        values = {key: read() for key, (widget, read) in self.entries.items()}
        # Only the text of a file may be left empty.
        missing = next((field for field in fields if field.default is field.empty and field.name != "text"
                        and not values[field.name].strip()), None)
        if missing is not None:
            self.result_view.error(f"Please fill in: {field_label(missing.name)}")
            self.entries[missing.name][0].setFocus()
            return
        asked = self.console.confirmation(name, values)
        if asked and not confirm(self, *asked, self.console.title(name)):
            return
        for field in fields:
            if secret(field):
                self.entries[field.name][0].clear()
        self.waiting = self.form_id
        self.run(name, lambda: self.console.invoke(name, values), self.form_id)

    # ------------------------------------------------------------ terminal ---
    def write_terminal(self, name, text, failed=False):
        """Add a command and its result, with colors for headings and problems."""
        cursor = self.output.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)

        def add(words, color, bold=False):
            look = QTextCharFormat()
            look.setFont(theme.font(13, bold, mono=True))
            look.setForeground(QColor(color))
            cursor.insertText(words + "\n", look)

        add(("" if self.output.document().isEmpty() else "\n") + f"❯ {name}", LILAC, True)
        lines = text.split("\n")
        for i, row in enumerate(lines):
            under = lines[i + 1] if i + 1 < len(lines) else ""
            if failed or re.match(r"!\s+\d|RESULT: PROBLEM", row):
                add(row, "#ff9d94")
            elif re.match(r"~\s+\d", row):
                add(row, "#ffc46b")
            elif re.match(r"\+\s+\d|RESULT: OK", row):
                add(row, "#7fdcab")
            elif re.fullmatch(r"[- ]*-[- ]*", row):
                add(row, "#65517c")
            elif re.fullmatch(r"-[- ]*", under) or (len(row) > 3 and row.isupper()):
                add(row, "#ffffff", True)
            else:
                add(row, "#dcd5e6")
        bar = self.output.verticalScrollBar()
        bar.setValue(bar.maximum())

    def submit(self):
        if self.pending:                                # keep the text until the last command is done
            return
        command = self.line.text().strip()
        self.line.clear()
        if not command:
            return
        self.line.remember(command)
        # Display only a recognized command name; arguments can contain private data.
        name = command.split()[0]
        name = name if name in self.console.commands or name == "help" else "Command"
        try:
            action = self.console.prepare(command, self._ask_password)      # passwords are asked for here
        except Exception as exc:
            self.write_terminal(name, str(exc), failed=True)
        else:
            self.run(name, action)
        self.line.setFocus()

    def _ask_password(self, field):
        value = ask_password(self, field_label(field))
        if value is None:
            raise ValueError("Command cancelled.")
        return value

    # -------------------------------------------------------------- window ---
    def toggle_fullscreen(self):
        self.showNormal() if self.isFullScreen() else self.showFullScreen()

    def showNormalAgain(self):
        if self.isFullScreen():
            self.showNormal()

    def closeEvent(self, event):
        self.clock.stop()
        self.close_screens()
        self.jobs.shutdown(cancel_futures=True)         # let a running service end before the session does
        event.accept()


def open_window(console, title):
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName("Team OS")
    theme.apply(app)
    window = Window(console, title)
    space = app.primaryScreen().availableSize()
    window.resize(min(1240, space.width() - 40), min(800, space.height() - 60))
    window.show()
    window.raise_()
    window.activateWindow()
    app.exec()
    window.deleteLater()
