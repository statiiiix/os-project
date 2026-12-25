"""The "Process Sync" app: a sandbox where the user writes processes and tries to break them.

The screen only shows and controls ``process_sync/sandbox.py``. It works like the
timer of a CPU: while it runs, every tick lets one process do one instruction.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import QLineEdit, QPlainTextEdit, QSizePolicy, QSlider, QTextEdit, QWidget

from gui import theme
from gui.theme import ACCENT, AMBER, AMBER_SOFT, BLUE, GREEN, GREEN_SOFT, GREY, INK, MUTED, NIGHT, RED, RED_SOFT
from gui.widgets import Choice, Grid, HelpIcon, Switch, button, card, columns, label, rows, tip
from process_sync.examples import EXAMPLES, load
from process_sync.sandbox import (
    BAD, BLOCKED, ENDED, FOREVER, GOOD, INFO, INSTRUCTIONS, SETTINGS, STOPPED, USER, WAIT, Sandbox, short,
)

KIND_COLORS = {INFO: INK, WAIT: AMBER, GOOD: GREEN, BAD: RED, USER: ACCENT}
STATE_COLORS = {"ready": INK, "running": GREEN, BLOCKED: AMBER, STOPPED: BLUE,
                "finished": GREY, "killed": GREY, "crashed": RED}
RESULT_COLORS = {INFO: (theme.SIDE, MUTED), GOOD: (GREEN_SOFT, GREEN), BAD: (RED_SOFT, RED), WAIT: (AMBER_SOFT, AMBER)}
TICK_MS = 40
SWITCHES = {
    "protect":
        "On: the OS locks every file while a process uses it, so nobody can change it in between. "
        "Off: only the lock lines in a program do that, and processes can overwrite each other's work. "
        "It counts from the next round of a process.",
    "prevent":
        "On: every process gets all its locks at the start, in the order A to Z. Then a circle of waiting "
        "is impossible. Off: processes take locks one by one, when they need them.",
    "recover":
        "On: when processes wait for each other in a circle, the OS ends one of them. "
        "Off: they stay stuck until you kill one.",
    "random_order":
        "Off: processes go on in the order in which the scheduler gave them a CPU. "
        "On: any process that is ready may be next.",
}

# Programs to start from: (name, program, times, first values of its semaphores).
STARTS = [
    ("Write your own", "", 1, {}),
    ("Add 5 to a.txt", "read a.txt\nadd 5\nwrite a.txt", 1, {}),
    ("Add 5 to a.txt, with a lock", "lock a.txt\nread a.txt\nadd 5\nwrite a.txt\nunlock a.txt", 1, {}),
    ("Add a.txt to b.txt, with locks",
     "lock a.txt\nlock b.txt\nread b.txt\nadd a.txt\nwrite b.txt\nunlock b.txt\nunlock a.txt", 1, {}),
    ("Add b.txt to a.txt, with locks",
     "lock b.txt\nlock a.txt\nread a.txt\nadd b.txt\nwrite a.txt\nunlock a.txt\nunlock b.txt", 1, {}),
    ("Add a line of text", "read notes.txt\nadd hello\nwrite notes.txt", 1, {}),
    ("Read a file and check it", "read a.txt\nwork\ncheck a.txt", FOREVER, {}),
    ("Producer", "wait free\nset 7\nput queue.txt\nsignal items", FOREVER, {"free": 3, "items": 0}),
    ("Consumer", "wait items\ntake queue.txt\nsignal free", FOREVER, {"free": 3, "items": 0}),
]
TIMES = {"once": 1, "3 times": 3, "10 times": 10, "forever": FOREVER}
HELP = "One instruction on each line:\n" + "\n".join(
    f"{f'{word} {needs}'.strip()}: {text}" for word, (needs, text) in INSTRUCTIONS.items())


class SyncPanel(QWidget):
    def __init__(self, parent=None, sandbox=None, ai=None, console=None):
        super().__init__(parent)
        self.setObjectName("page")
        self.sandbox = sandbox or Sandbox()
        self.ai, self.console = ai, console     # process_sync_ai, if it is loaded
        self.running = False
        self.due = 0.0              # instructions that should have happened by now
        self.logged = 0             # the last event that is on the screen
        self.message_until = 0      # how many ticks a message about the user's input stays
        self.first_values = {}
        self.example_files = set()  # files that the example on the screen made
        self.result_look = None
        self._build()
        self._pick_start()
        self.show_state()
        self.timer = QTimer(self, interval=TICK_MS)
        self.timer.timeout.connect(self._tick)
        self.timer.start()

    # ------------------------------------------------------------- layout ---
    def _button(self, layout, text, action, kind=""):
        made = button(text, lambda: self._do(action), kind)
        layout.addWidget(made)
        return made

    def _title(self, layout, text, about):
        row = columns(gap=4)
        row.addWidget(label(text, 14, bold=True))
        row.addWidget(HelpIcon(about))
        row.addStretch()
        layout.addLayout(row)

    def _switch(self, layout, text, on, about, action):
        switch = Switch(text, on)
        switch.clicked.connect(lambda: self._do(action))
        layout.addWidget(switch)
        layout.addWidget(HelpIcon(about))
        layout.addSpacing(8)
        return switch

    def _table(self, layout, name, headings, widths):
        frame = card()
        table = Grid(headings, row_height=30)
        table.setAccessibleName(name)
        for i, width in enumerate(widths):
            table.setColumnWidth(i, width)
        table.horizontalHeader().setStretchLastSection(True)
        table.setMinimumHeight(110)
        rows(frame, 5).addWidget(table)
        layout.addWidget(frame, 1)
        return table

    def _build(self):
        page = rows(self, 20, 10)

        # Top: the CPU
        top = columns()
        top.addWidget(label("Process Sync", 22, bold=True))
        top.addSpacing(12)
        self.run_button = self._button(top, "Run", self.toggle_run, "primary")
        self.run_button.setMinimumWidth(84)
        self._button(top, "One step", self.step)
        top.addSpacing(8)
        top.addWidget(label("Slow", 12, MUTED))
        self.speed = QSlider(Qt.Orientation.Horizontal)     # powers of ten, times 100
        self.speed.setRange(0, 230)
        self.speed.setValue(30)
        self.speed.setFixedWidth(110)
        self.speed.setAccessibleName("Speed")
        top.addWidget(self.speed)
        top.addWidget(label("Fast", 12, MUTED))
        top.addStretch()
        self._button(top, "Run again", self.run_again)
        self._button(top, "Start over", self.start_over)
        page.addLayout(top)

        # Ready-made examples: they fill in the processes, and wait for Run
        choose = columns(gap=8)
        choose.addWidget(label("Show me", bold=True))
        self.example = Choice(["Pick an example"] + [example.name for example in EXAMPLES])
        self.example.setAccessibleName("Example")
        self.example.setMinimumWidth(190)
        self.example.activated.connect(lambda: self._do(self.show_example))
        choose.addWidget(self.example)
        self.problem_button = self._button(choose, "The problem", self.show_example)
        self.fix_button = self._button(choose, "The fix", lambda: self.show_example(fixed=True))
        choose.addWidget(HelpIcon("Fills in the processes and explains them. Nothing happens until you press Run or "
                                  "One step. The processes that are here now are removed."))
        choose.addStretch()
        page.addLayout(choose)
        self.lesson = label("", 13, wrap=True)
        self.lesson.setTextFormat(Qt.TextFormat.RichText)
        self.lesson.setAccessibleName("Explanation of the example")
        self.lesson.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        page.addWidget(self.lesson)
        self._explain(None)

        # The settings of the OS: they decide what happens to the processes
        settings = columns(gap=2)
        self.switches = {}
        for name, about in SWITCHES.items():
            self.switches[name] = self._switch(settings, SETTINGS[name], getattr(self.sandbox, name), about,
                                               lambda n=name: self.sandbox.set_option(n, self.switches[n].isChecked()))
        settings.addStretch()
        page.addLayout(settings)
        if self.ai is not None:
            self._build_ai(page)

        # What is wrong now
        self.result = label("", 13, bold=True, wrap=True)
        self.result.setContentsMargins(14, 10, 14, 10)
        self.result.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum)
        page.addWidget(self.result)

        body = columns(gap=16)
        page.addLayout(body, 1)
        left, middle, right = rows(gap=7), rows(gap=7), rows(gap=7)
        side = QWidget()
        side.setFixedWidth(210)
        side.setLayout(left)
        body.addWidget(side)
        body.addLayout(middle, 5)
        body.addLayout(right, 3)

        # Left: write a process
        self._title(left, "New process", HELP)
        self.start = Choice(s[0] for s in STARTS)
        self.start.setCurrentIndex(1)
        self.start.setAccessibleName("Example program")
        self.start.activated.connect(lambda: self._pick_start())
        left.addWidget(self.start)
        self.program = QPlainTextEdit()
        self.program.setObjectName("field")
        self.program.setFont(theme.font(13, mono=True))
        self.program.setPlaceholderText("Write one instruction on each line")
        self.program.setAccessibleName("Program")
        self.program.setTabChangesFocus(True)
        self.program.setCursorWidth(2)
        left.addWidget(self.program, 1)
        words = label("Instructions: " + ", ".join(INSTRUCTIONS), 12, MUTED, wrap=True)
        left.addWidget(words)
        repeat = columns()
        repeat.addWidget(label("Do this"))
        self.times = Choice(TIMES)
        self.times.setAccessibleName("How many times")
        repeat.addWidget(self.times, 1)
        left.addLayout(repeat)
        self.create_button = self._button(left, "Create process", self.create, "primary")

        # Middle: everything that exists
        self._title(middle, "Processes", "Every process is a real thread, and an app of the OS: App is its number in the "
                    "scheduler. Select one to control it.")
        self.table = self._table(middle, "Processes", ["Name", "App", "State", "Next instruction", "Memory", "Round",
                                                       "Has locked"], (52, 46, 72, 128, 68, 56, 84))
        self.table.itemSelectionChanged.connect(self._show_controls)
        control = columns(gap=6)
        self.step_one = self._button(control, "Step", lambda: self.step(self._selected()))
        self.step_one.setToolTip(tip("Let only this process do one instruction."))
        self.stop_button = self._button(control, "Stop", self._stop)
        self.kill_button = self._button(control, "Kill", lambda: self.sandbox.kill(self._selected()))
        self.copy_button = self._button(control, "Edit a copy", self._copy)
        control.addStretch()
        self._button(control, "Clear ended", self.sandbox.clear_ended, "link")
        middle.addLayout(control)
        middle.addSpacing(4)

        self._title(middle, "Files and semaphores",
                    "Files are real and are kept in " + self.sandbox.disk.place + ". You can change them at any time, "
                    "also while processes run. \"Should be\" is the number if no work was lost.")
        self.shared = self._table(middle, "Files and semaphores", ["Name", "Says", "Should be", "Locked by", "Waiting"],
                                  (130, 90, 80, 80, 70))
        self.shared.itemSelectionChanged.connect(self._pick_shared)
        edit = columns(gap=6)
        self.name, self.value = QLineEdit("a.txt"), QLineEdit("0")
        for text, field, width in (("Name", self.name, 84), ("Says", self.value, 64)):
            field.setAccessibleName(text)
            field.setMinimumWidth(width)
            edit.addWidget(label(text))
            edit.addWidget(field, 1)
        self.value.returnPressed.connect(lambda: self._do(self._save_file))
        middle.addLayout(edit)
        save = columns(gap=6)
        self._button(save, "Save file", self._save_file)
        self._button(save, "Set semaphore", self._save_semaphore)
        self._button(save, "Delete", lambda: self.sandbox.delete_file(self.name.text().strip()))
        save.addStretch()
        middle.addLayout(save)

        # Right: what happened
        self._title(right, "What happened", "Every instruction, in the real order. Red lines are problems.")
        frame = card()
        self.history = QTextEdit()
        self.history.setObjectName("text")
        self.history.setReadOnly(True)
        self.history.setAccessibleName("What happened")
        self.history.setMinimumWidth(170)
        self.history.document().setMaximumBlockCount(3000)
        self.history.setPlaceholderText("Nothing yet.")
        rows(frame, 6).addWidget(self.history)
        right.addWidget(frame, 1)

    def _build_ai(self, page):
        row = columns(gap=2)
        self.ai_acts = self._switch(
            row, "AI may stop apps", self.ai.monitor.automatic,
            "A machine learning model that knows normal behaviour. It watches all apps and sign-ins of the "
            "OS, for example for a fork bomb or password guessing. On: it stops the apps of an attack. "
            "Off: it only reports. Only an admin can change this.", self._switch_ai)
        self.ai_acts.setEnabled(self.console.role == "admin")
        self.ai_text = label("", 13, MUTED)
        self.ai_look = None
        row.addWidget(self.ai_text, 1)
        page.addLayout(row)

    # ------------------------------------------------------------ actions ---
    def _do(self, action):
        """Do what the user asked, and explain it if that is not possible."""
        try:
            action()
        except Exception as error:
            self._say(str(error), NIGHT, "white")
            self.message_until = 4000 // TICK_MS
        else:
            self.message_until = 0
        self.show_state()

    def _say(self, text, background, color):
        if self.result_look != (text, background, color):
            self.result_look = (text, background, color)
            self.result.setText(text)
            self.result.setStyleSheet(f"background: {background}; color: {color}; border-radius: 10px;")

    def show_example(self, fixed=False):
        """Fill in the processes of the chosen example. The user presses Run."""
        if self.example.currentIndex() == 0:
            self._explain(None)
            return
        example = EXAMPLES[self.example.currentIndex() - 1]
        self.pause()
        self.example_files = load(self.sandbox, example.fixed if fixed else example.problem, self.example_files)
        self.history.clear()
        for name, switch in self.switches.items():
            switch.setChecked(getattr(self.sandbox, name))
        self._explain(example, fixed)

    def _explain(self, example, fixed=False):
        self.lesson.setVisible(example is not None)
        self.problem_button.setVisible(example is not None and fixed)
        self.fix_button.setVisible(example is not None and not fixed and example.fixed is not None)
        if example is not None:
            setup = example.fixed if fixed else example.problem
            self.lesson.setText(f"<b>{example.name}{', fixed' if fixed else ''}. Press Run and watch:</b> {setup.watch}"
                                f"<br><b>Why:</b> {setup.why}")

    def _pick_start(self):
        """Put a program in the editor. The user can change everything in it."""
        name, program, repeat, self.first_values = STARTS[self.start.currentIndex()]
        self._edit(program, repeat)

    def _edit(self, program, repeat):
        self.program.setPlainText(program)
        if repeat not in TIMES.values():
            TIMES[f"{repeat} times"] = repeat
        text = next(text for text, times in TIMES.items() if times == repeat)
        if self.times.findText(text) < 0:
            self.times.addItem(text)
        self.times.setCurrentText(text)

    def create(self):
        process = self.sandbox.create(self.program.toPlainText(), TIMES[self.times.currentText()], self.first_values)
        for word, name in process.program:          # so that a first try does not crash on a missing file
            if word == "read" and name not in self.sandbox.files and name == "notes.txt":
                self.sandbox.set_file(name, "")

    def _selected(self):
        chosen = self.table.selected()
        if chosen is None:
            raise ValueError("Select a process in the table first.")
        return chosen

    def _stop(self):
        process = self.sandbox.get(self._selected())
        self.sandbox.stop(process.pid, not process.stopped)

    def _copy(self):
        process = self.sandbox.get(self._selected())
        self.first_values = {}
        self._edit(process.text, process.repeat)
        self.program.setFocus()

    def _pick_shared(self):
        chosen = self.shared.selected()
        if chosen:
            kind, name = chosen
            self.name.setText(name)
            self.value.setText(" ".join(self.sandbox.files.get(name, "").splitlines()) if kind == "file"
                               else str(self.sandbox.semaphores.get(name, 0)))

    def _save_file(self):
        self.sandbox.set_file(self.name.text(), self.value.text())

    def _save_semaphore(self):
        try:
            value = int(self.value.text())
        except ValueError:
            raise ValueError("A semaphore needs a whole number, such as 1.") from None
        self.sandbox.set_semaphore(self.name.text(), value)

    def start_over(self):
        self.pause()
        self.sandbox.reset()
        self.example.setCurrentIndex(0)
        self._explain(None)

    def run_again(self):
        """The same processes and files, with the settings of now."""
        self.pause()
        self.sandbox.again()
        self.toggle_run()

    def _switch_ai(self):
        try:
            self.ai.sys_automatic_actions(self.console.session_id, "on" if self.ai_acts.isChecked() else "off")
        finally:
            self.ai_acts.setChecked(self.ai.monitor.automatic)

    # ---------------------------------------------------------------- run ---
    def toggle_run(self):
        self.running = not self.running
        self.due = 1.0
        self.run_button.setText("Pause" if self.running else "Run")

    def pause(self):
        if self.running:
            self.toggle_run()

    def step(self, pid=None):
        self.pause()
        if not self.sandbox.step(pid, 0.5):
            raise ValueError("No process can run. Create one, or continue or kill the ones that wait.")

    def _tick(self):
        """The timer of the CPU. The slider goes from 1 to 200 instructions in a second."""
        if self.running:
            self.due = min(self.due + 10 ** (self.speed.value() / 100) * TICK_MS / 1000, 10)
            while self.due >= 1 and self.sandbox.step(patience=0):
                self.due -= 1
        if self.message_until:
            self.message_until -= 1
        if self.isVisible():
            self.show_state()

    def showEvent(self, event):
        super().showEvent(event)
        if not self.sandbox.closed:
            self._do(self.sandbox.refresh)          # files can also be changed in the terminal

    def closeEvent(self, event):
        """The window closes this screen when the session ends."""
        self.timer.stop()
        self.sandbox.close()
        event.accept()

    # --------------------------------------------------------------- show ---
    def show_state(self):
        box = self.sandbox
        with box.lock:
            circle = box.cycle()
            processes = [(p.pid, (
                p.name, f"#{p.app}" if p.app else "", p.shown_state,
                f"waits for {p.waits_for.split()[1]}" if p.waits_for else p.next,
                "" if p.memory is None else short(p.memory, 24),
                p.round if p.repeat == FOREVER else f"{p.round}/{p.repeat}", ", ".join(box.holds(p))),
                STATE_COLORS["crashed" if p in circle else p.shown_state]) for p in box.processes]
            shared = []
            for name, text in sorted(box.files.items()):
                should, owner = box.expected.get(name), box.holder.get(name)
                wrong = should is not None and text.strip() != str(should)
                shared.append((("file", name), (
                    name, short(text, 30), "" if should is None else should, owner.name if owner else "",
                    ", ".join(p.name for p in box.waiting.get(("lock", name), []))), RED if wrong else INK))
            for name, value in sorted(box.semaphores.items()):
                shared.append((("semaphore", name), (
                    f"{name} (semaphore)", value, "", "",
                    ", ".join(p.name for p in box.waiting.get(("wait", name), []))), ACCENT))
            events = [e for e in box.events if e.number > self.logged]
            restarted = not box.events and not self.history.document().isEmpty()
            text, kind = box.verdict()
        self.table.fill(processes)
        self.shared.fill(shared)
        if restarted:
            self.history.clear()
        if events:
            self._write(events)
        if not self.message_until:
            self._say(text, *RESULT_COLORS[kind])
        if self.ai is not None:
            try:
                look = self.ai.ai_line(self.console.session_id)
            except PermissionError:                 # signed out: this screen is about to close
                look = "", False
            if look != self.ai_look:
                self.ai_look = look
                self.ai_text.setText(look[0])
                self.ai_text.setStyleSheet(f"color: {RED if look[1] else MUTED}; background: transparent;")
        self._show_controls()

    def _write(self, events):
        cursor = QTextCursor(self.history.document())
        cursor.movePosition(QTextCursor.MoveOperation.End)
        for event in events:
            look = QTextCharFormat()
            look.setForeground(QColor(KIND_COLORS[event.kind]))
            look.setFont(theme.font(13, event.kind == BAD))
            if not self.history.document().isEmpty():
                cursor.insertBlock()
            cursor.insertText(f"{event.who} {event.text}", look)
            self.logged = event.number
        bar = self.history.verticalScrollBar()
        bar.setValue(bar.maximum())

    def _show_controls(self):
        """Only offer what can be done with the selected process."""
        chosen = self.table.selected()
        process = next((p for p in self.sandbox.processes if p.pid == chosen), None)
        alive = process is not None and process.state not in ENDED
        for control, possible in ((self.step_one, alive and process.state != BLOCKED), (self.stop_button, alive),
                                  (self.kill_button, alive), (self.copy_button, process is not None)):
            control.setEnabled(possible)
        self.stop_button.setText("Continue" if alive and process.stopped else "Stop")
