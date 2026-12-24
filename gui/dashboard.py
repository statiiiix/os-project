"""The dashboard: live panels of the services, with buttons in their rows, and what is happening in the system.

A panel is a function(session_id) that returns a dict of facts, or a list of rows (dicts). A row may have
"_actions": [[text on the button, command, {setting: value}], ...].
"""
import time

from PySide6.QtCore import QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import QButtonGroup, QHeaderView, QTextEdit, QWidget

from . import theme
from .glossary import cell, field_help, field_label, table
from .theme import AMBER, GREEN, INK, MUTED, RED
from .widgets import Grid, button, card, columns, label, rows, tip

EVERY = 1000              # ms between two looks at the services
PAUSE_AFTER = 300         # seconds without the mouse or keyboard. Looking counts as using the session, so an
                          # open dashboard would otherwise keep somebody signed in for ever.
MAX_EVENTS = 300
LEVELS = {"warning": AMBER, "error": RED, "bad": RED, "danger": RED, "good": GREEN, "success": GREEN}


class Dashboard(QWidget):
    _loaded = Signal(object, object, object, str)     # panel, its content, new events, problem

    def __init__(self, console, jobs, act):
        """``jobs`` runs the services, and ``act(command, values)`` is called for a button in a row."""
        super().__init__()
        self.setObjectName("page")
        self.console, self.jobs, self.act = console, jobs, act
        self.panel = next(iter(console.panels), None)
        self.loading = self.again = self.closed = False
        self.last_event = [0] * len(console.feeds)
        self.keys, self.grid, self.actions = None, None, []
        self.used, self.place = time.monotonic(), None
        layout = rows(self, 28, 10)
        layout.addWidget(label("Dashboard", 24, bold=True))
        self.message = label("What the system is doing now. It refreshes by itself.", 14, MUTED, wrap=True)
        layout.addWidget(self.message)
        tabs = columns(gap=6)
        self.tabs = QButtonGroup(self)
        for name in console.panels:
            tab = button(name, lambda n=name: self.show_panel(n))
            tab.setCheckable(True)
            tab.setProperty("tab", True)
            tab.setChecked(name == self.panel)
            tab.setAccessibleName(name)
            self.tabs.addButton(tab)
            tabs.addWidget(tab)
        tabs.addStretch()
        layout.addLayout(tabs)
        self.frame = card()
        self.inside = rows(self.frame, 6)
        layout.addWidget(self.frame, 3)
        if console.feeds:
            layout.addWidget(label("What's happening", 15, bold=True))
            box = card()
            self.log = QTextEdit()
            self.log.setObjectName("text")
            self.log.setReadOnly(True)
            self.log.document().setMaximumBlockCount(MAX_EVENTS)
            self.log.setAccessibleName("What's happening")
            rows(box, 10).addWidget(self.log)
            layout.addWidget(box, 2)
        self._loaded.connect(self._show)
        self.timer = QTimer(self, interval=EVERY)
        self.timer.timeout.connect(self.tick)

    def showEvent(self, event):
        self.used = time.monotonic()
        self.timer.start()
        self.refresh()

    def hideEvent(self, event):
        self.timer.stop()

    def closeEvent(self, event):
        self.closed = True
        self.timer.stop()

    def tick(self):
        place = (QCursor.pos(), self.window().focusWidget())
        if place != self.place:
            self.place, self.used = place, time.monotonic()
        if time.monotonic() - self.used < PAUSE_AFTER:
            self.refresh()

    def say(self, text, failed=False):
        self.message.setText(text)
        self.message.setStyleSheet(f"color: {RED if failed else GREEN}; background: transparent;")

    def show_panel(self, name):
        self.panel = name
        self.refresh()

    def refresh(self):
        """Ask the services on their own thread. One question at a time, so a slow one is not asked twice."""
        if self.closed:
            return
        if self.loading:
            self.again = True
            return
        self.loading = True
        panel, session, console, last = self.panel, self.console.session_id, self.console, self.last_event

        def work():
            content, events, problem = None, [], ""
            try:
                if panel is not None:
                    content = console.panels[panel](session)
                for i, feed in enumerate(console.feeds):
                    new = feed(session, last[i])
                    last[i] = max([last[i]] + [event["id"] for event in new])
                    events += new
            except Exception as error:
                problem = str(error) or type(error).__name__
            if not self.closed:
                self._loaded.emit(panel, content, events, problem)

        self.jobs.submit(work)

    def _show(self, panel, content, events, problem):
        self.loading = False
        if self.closed:
            return
        for event in events:
            self._add_event(event)
        if problem:
            self.say(problem, failed=True)
        elif panel == self.panel and content is not None:
            self._show_panel(panel, content)
        if self.again:
            self.again = False
            self.refresh()

    def _show_panel(self, panel, content):
        if isinstance(content, dict):
            records, actions = [{"item": key, "result": cell(key, value)} for key, value in content.items()], []
        else:
            actions = [row.get("_actions", []) for row in content]
            records = [{key: value for key, value in row.items() if key != "_actions"} for row in content]
        keys, values = table(records)
        if (panel, keys, any(actions)) != self.keys:
            self.keys = (panel, keys, any(actions))
            self._new_grid(keys, any(actions))
        self.grid.fill([(i, tuple(row), INK) for i, row in enumerate(values)])
        for i, wanted in enumerate(actions):
            if i >= len(self.actions):
                self.actions.append(None)
            if self.actions[i] != wanted:             # only then, so that a button does not vanish under the mouse
                self.actions[i] = wanted
                self.grid.setCellWidget(i, len(keys), self._buttons(wanted))
                width = max((self.grid.cellWidget(r, len(keys)).sizeHint().width() for r in range(i + 1)
                             if self.grid.cellWidget(r, len(keys))), default=0)
                self.grid.setColumnWidth(len(keys), width)
        del self.actions[len(values):]

    def _new_grid(self, keys, with_buttons):
        if self.grid is not None:
            self.inside.removeWidget(self.grid)
            self.grid.hide()
            self.grid.deleteLater()
        self.actions = []
        self.grid = Grid([field_label(key) for key in keys] + [""] * with_buttons, 44 if with_buttons else 36)
        self.grid.setAccessibleName(self.panel)
        header = self.grid.horizontalHeader()
        header.setMinimumSectionSize(120)             # a small window scrolls sideways instead of hiding names
        for i, key in enumerate(keys):
            header.setSectionResizeMode(i, QHeaderView.ResizeMode.Stretch)
            if field_help(key):
                self.grid.horizontalHeaderItem(i).setToolTip(tip(field_help(key)))
        self.inside.addWidget(self.grid)

    def _buttons(self, actions):
        box = QWidget()
        line = columns(box, 4, 4)
        for text, command, values in actions:
            press = button(text, lambda c=command, v=values: self.act(c, dict(v)))
            press.setProperty("small", True)
            line.addWidget(press)
            press.ensurePolished()                    # so that the size is known with the style of the button
            press.setMinimumWidth(press.sizeHint().width())
        line.addStretch()
        return box

    def _add_event(self, event):
        bar = self.log.verticalScrollBar()
        at_end = bar.value() >= bar.maximum() - 4     # somebody who reads older lines is not moved
        cursor = QTextCursor(self.log.document())
        cursor.movePosition(QTextCursor.MoveOperation.End)
        look = QTextCharFormat()
        look.setFont(theme.font(12, mono=True))
        look.setForeground(QColor(LEVELS.get(event.get("level"), INK)))
        cursor.insertText(("" if self.log.document().isEmpty() else "\n") + f"{event['time']}  {event['text']}", look)
        if at_end:
            bar.setValue(bar.maximum())
