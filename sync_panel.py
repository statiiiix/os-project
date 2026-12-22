"""The "Process Sync" app: a sandbox where the user writes processes and tries to break them.

The screen only shows and controls ``process_sync/sandbox.py``. It works like the
timer of a CPU: while it runs, every tick lets one process do one instruction.
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from gui.widgets import FONT, INK, MONO, MUTED, NIGHT, PAPER, PLUM, help_icon, hide_tip
from process_sync.sandbox import (
    BAD, BLOCKED, ENDED, FOREVER, GOOD, INFO, INSTRUCTIONS, STOPPED, USER, WAIT, Sandbox, short,
)

CARD, LINE, SOFT = "#ffffff", "#d8d2dd", "#ece8f1"
GREEN, AMBER, RED, BLUE, GREY = "#1f7a4d", "#a85f00", "#b3261e", "#3d5a98", "#8a8593"
KIND_COLORS = {INFO: INK, WAIT: AMBER, GOOD: GREEN, BAD: RED, USER: PLUM}
STATE_COLORS = {"ready": INK, "running": GREEN, BLOCKED: AMBER, STOPPED: BLUE,
                "finished": GREY, "killed": GREY, "crashed": RED}
TICK_MS = 40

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


class SyncPanel(tk.Frame):
    command = "spawn"           # the menu entry that belongs to this screen

    def __init__(self, parent, sandbox=None):
        super().__init__(parent, bg=PAPER)
        self.sandbox = sandbox or Sandbox()
        self.running = False
        self.timer = None
        self.due = 0.0              # instructions that should have happened by now
        self.logged = 0             # the last event that is on the screen
        self.message_until = 0      # how many ticks a message about the user's input stays
        self._styles()
        self._build()
        self._pick_start()
        self.bind("<Destroy>", self._closed)
        self.bind("<Map>", lambda e: e.widget is self and self._do(self.sandbox.refresh))
        self._tick()

    # ------------------------------------------------------------- layout ---
    def _styles(self):
        style = ttk.Style(self)
        style.configure("Run.TButton", background=PLUM, foreground="white", borderwidth=0,
                        font=(FONT, 13, "bold"), padding=(16, 7), width=6)
        style.map("Run.TButton", background=[("active", "#694db5")])
        style.configure("Box.TButton", font=(FONT, 12), padding=(8, 5))
        style.configure("Sync.TCheckbutton", background=PAPER, foreground=INK, font=(FONT, 12))
        style.map("Sync.TCheckbutton", background=[("active", PAPER)])
        style.configure("Sync.Horizontal.TScale", background=PAPER)
        style.configure("Box.Treeview", background=CARD, fieldbackground=CARD, foreground=INK,
                        rowheight=25, borderwidth=0, font=(FONT, 12))
        style.map("Box.Treeview", background=[("selected", "#e4dcf5")])
        style.configure("Box.Treeview.Heading", background=SOFT, foreground=INK, relief="flat",
                        font=(FONT, 11, "bold"), padding=(4, 3))

    def _text(self, parent, text="", size=12, color=INK, bold=False, **options):
        return tk.Label(parent, text=text, bg=parent["bg"], fg=color, anchor="w", justify="left",
                        font=(FONT, size, "bold" if bold else "normal"), **options)

    def _button(self, parent, text, action, side="left"):
        button = ttk.Button(parent, text=text, style="Box.TButton", width=-1, command=lambda: self._do(action))
        button.pack(side=side, padx=(0, 5))
        return button

    def _row(self, parent, **options):
        row = tk.Frame(parent, bg=parent["bg"])
        row.pack(fill="x", **options)
        return row

    def _title(self, parent, text, about):
        row = self._row(parent, pady=(8, 3))
        self._text(row, text, 13, bold=True).pack(side="left")
        help_icon(row, about).pack(side="left", padx=4)
        return row

    def _entry(self, parent, caption, value, width):
        self._text(parent, caption).pack(side="left", padx=(0, 4))
        variable = tk.StringVar(self, value)
        entry = ttk.Entry(parent, textvariable=variable, width=width, font=(FONT, 12))
        entry.pack(side="left", padx=(0, 7))
        entry.variable = variable
        return entry

    def _table(self, parent, columns, height):
        """columns: (key, heading, width, may grow)"""
        box = tk.Frame(parent, bg=CARD, highlightthickness=1, highlightbackground=LINE)
        table = ttk.Treeview(box, show="headings", columns=[c[0] for c in columns], height=height,
                             selectmode="browse", style="Box.Treeview")
        for key, heading, width, grows in columns:
            table.heading(key, text=heading, anchor="w")
            table.column(key, width=width, minwidth=30, stretch=grows, anchor="w")
        bar = ttk.Scrollbar(box, command=table.yview)
        table.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        table.pack(side="left", fill="both", expand=True)
        table.box = box
        return table

    def _build(self):
        # Top: the CPU
        top = tk.Frame(self, bg=PAPER, padx=14)
        top.pack(fill="x", pady=(10, 0))
        self.run_button = ttk.Button(top, text="Run", style="Run.TButton", command=self.toggle_run)
        self.run_button.pack(side="left", padx=(0, 6))
        self._button(top, "One step", self.step)
        self._text(top, "Slow").pack(side="left", padx=(8, 3))
        self.speed = tk.DoubleVar(self, 0.3)
        ttk.Scale(top, from_=0, to=2.3, variable=self.speed, length=90,
                  style="Sync.Horizontal.TScale").pack(side="left")
        self._text(top, "Fast").pack(side="left", padx=(3, 12))
        self.random_order, self.recover = tk.BooleanVar(self, False), tk.BooleanVar(self, False)
        for text, variable, name, about in (
                ("Random order", self.random_order, "random_order",
                 "Off: processes get the CPU in turns. On: any process may be next, like on a busy computer."),
                ("OS breaks deadlocks", self.recover, "recover",
                 "On: when processes wait for each other in a circle, the OS ends one of them. "
                 "Off: they stay stuck until you kill one.")):
            ttk.Checkbutton(top, text=text, variable=variable, style="Sync.TCheckbutton",
                            command=lambda v=variable, n=name: setattr(self.sandbox, n, v.get())).pack(side="left")
            help_icon(top, about).pack(side="left", padx=(2, 10))
        self._button(top, "Start over", self.start_over, side="right")

        # Bottom: what is wrong now
        self.result = self._text(self, size=13, bold=True, padx=14, pady=9)
        self.result.pack(side="bottom", fill="x")
        self.result.bind("<Configure>", lambda e: self.result.configure(wraplength=e.width - 30))

        body = tk.Frame(self, bg=PAPER, padx=14)
        body.pack(fill="both", expand=True, pady=(0, 8))
        body.rowconfigure(0, weight=1)
        body.columnconfigure(1, weight=1)
        body.columnconfigure(2, weight=1)
        left, middle, right = (tk.Frame(body, bg=PAPER) for _ in range(3))
        left.grid(row=0, column=0, sticky="nsew")
        middle.grid(row=0, column=1, sticky="nsew", padx=12)
        right.grid(row=0, column=2, sticky="nsew")

        # Left: write a process
        self._title(left, "New process", HELP)
        self.start = ttk.Combobox(left, values=[s[0] for s in STARTS], state="readonly", width=27, font=(FONT, 12))
        self.start.current(1)
        self.start.pack(fill="x")
        self.start.bind("<<ComboboxSelected>>", lambda e: self._pick_start())
        buttons = tk.Frame(left, bg=PAPER)
        buttons.pack(side="bottom", fill="x")
        repeat = self._row(buttons, pady=(6, 6))
        self._text(repeat, "Do this").pack(side="left", padx=(0, 6))
        self.times = ttk.Combobox(repeat, values=list(TIMES), state="readonly", width=9, font=(FONT, 12))
        self.times.pack(side="left")
        self.create_button = ttk.Button(buttons, text="Create process", style="Run.TButton",
                                        command=lambda: self._do(self.create))
        self.create_button.pack(fill="x")
        words = self._text(buttons, " ".join(INSTRUCTIONS), 11, MUTED, wraplength=225)
        words.pack(fill="x", pady=(6, 0), before=repeat)
        self.program = tk.Text(left, width=27, height=8, font=(MONO, 13), bg=CARD, fg=INK, insertbackground=INK,
                               relief="flat", highlightthickness=1, highlightbackground=LINE, highlightcolor=PLUM,
                               padx=8, pady=6, undo=True)
        self.program.pack(fill="both", expand=True, pady=(6, 0))
        self.program.bind("<Tab>", lambda e: (self.program.tk_focusNext().focus_set(), "break")[1])

        # Middle: everything that exists
        self._title(middle, "Processes", "Every process is a real thread. Select one to control it.")
        shared = tk.Frame(middle, bg=PAPER)
        shared.pack(side="bottom", fill="x")
        control = tk.Frame(middle, bg=PAPER)
        control.pack(side="bottom", fill="x", pady=(5, 0))
        self.table = self._table(middle, (("name", "Name", 44, False), ("state", "State", 64, False),
                                          ("next", "Next instruction", 110, True), ("memory", "Memory", 70, True),
                                          ("round", "Round", 48, False), ("locks", "Has locked", 80, True)), 4)
        self.table.box.pack(fill="both", expand=True)
        self.table.bind("<<TreeviewSelect>>", lambda e: self._show_controls())
        for state, color in STATE_COLORS.items():
            self.table.tag_configure(state, foreground=color)
        self.step_one = self._button(control, "Step this one", lambda: self.step(self._selected()))
        self.stop_button = self._button(control, "Stop", self._stop)
        self.kill_button = self._button(control, "Kill", lambda: self.sandbox.kill(self._selected()))
        self.copy_button = self._button(control, "Edit a copy", self._copy)
        self._button(control, "Clear ended", self.sandbox.clear_ended)

        self._title(shared, "Files and semaphores",
                    "Files are real and are kept in " + self.sandbox.disk.place + ". You can change them at any time, "
                    "also while processes run. \"Should be\" is the number if no work was lost.")
        self.shared = self._table(shared, (("name", "Name", 90, True), ("value", "Says", 90, True),
                                           ("should", "Should be", 70, False), ("locked", "Locked by", 74, False),
                                           ("waiting", "Waiting", 80, True)), 4)
        self.shared.box.pack(fill="x")
        self.shared.tag_configure(BAD, foreground=RED)
        self.shared.tag_configure("semaphore", foreground=PLUM)
        self.shared.bind("<<TreeviewSelect>>", lambda e: self._pick_shared())
        edit = self._row(shared, pady=(5, 0))
        self.name = self._entry(edit, "Name", "a.txt", 8)
        self.value = self._entry(edit, "Says", "0", 7)
        self.value.bind("<Return>", lambda e: self._do(self._save_file))
        self._button(edit, "Save file", self._save_file)
        self._button(edit, "Set semaphore", self._save_semaphore)
        self._button(edit, "Delete", lambda: self.sandbox.delete_file(self.name.variable.get().strip()))

        # Right: what happened
        self._title(right, "What happened", "Every instruction, in the real order. Red lines are problems.")
        box = tk.Frame(right, bg=CARD, highlightthickness=1, highlightbackground=LINE)
        box.pack(fill="both", expand=True)
        self.history = tk.Text(box, width=20, height=8, wrap="word", font=(FONT, 12), bg=CARD, fg=INK, relief="flat",
                               highlightthickness=0, padx=8, pady=6, spacing3=3, state="disabled", takefocus=False)
        bar = ttk.Scrollbar(box, command=self.history.yview)
        self.history.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.history.pack(side="left", fill="both", expand=True)
        for kind, color in KIND_COLORS.items():
            self.history.tag_configure(kind, foreground=color, lmargin2=14,
                                       font=(FONT, 12, "bold" if kind == BAD else "normal"))

    # ------------------------------------------------------------ actions ---
    def _do(self, action):
        """Do what the user asked, and explain it if that is not possible."""
        try:
            action()
        except Exception as error:
            self.result.configure(text=str(error), fg="white", bg=NIGHT)
            self.message_until = 4000 // TICK_MS
        else:
            self.message_until = 0
        self.show()

    def _pick_start(self):
        """Put a program in the editor. The user can change everything in it."""
        name, program, repeat, self.first_values = STARTS[self.start.current()]
        self.start.selection_clear()
        self._edit(program, repeat)

    def _edit(self, program, repeat):
        self.program.delete("1.0", "end")
        self.program.insert("1.0", program)
        if repeat not in TIMES.values():
            TIMES[f"{repeat} times"] = repeat
            self.times.configure(values=list(TIMES))
        self.times.set(next(text for text, times in TIMES.items() if times == repeat))

    def create(self):
        process = self.sandbox.create(self.program.get("1.0", "end"), TIMES[self.times.get()], self.first_values)
        for word, name in process.program:          # so that a first try does not crash on a missing file
            if word == "read" and name not in self.sandbox.files and name == "notes.txt":
                self.sandbox.set_file(name, "")

    def _selected(self):
        chosen = self.table.selection()
        if not chosen:
            raise ValueError("Select a process in the table first.")
        return int(chosen[0])

    def _stop(self):
        process = self.sandbox.get(self._selected())
        self.sandbox.stop(process.pid, not process.stopped)

    def _copy(self):
        process = self.sandbox.get(self._selected())
        self.first_values = {}
        self._edit(process.text, process.repeat)
        self.program.focus_set()

    def _pick_shared(self):
        chosen = self.shared.selection()
        if chosen:
            kind, name = chosen[0].split(":", 1)
            self.name.variable.set(name)
            self.value.variable.set(" ".join(self.sandbox.files.get(name, "").splitlines()) if kind == "file"
                                    else self.sandbox.semaphores.get(name, 0))

    def _save_file(self):
        self.sandbox.set_file(self.name.variable.get(), self.value.variable.get())

    def _save_semaphore(self):
        try:
            value = int(self.value.variable.get())
        except ValueError:
            raise ValueError("A semaphore needs a whole number, such as 1.") from None
        self.sandbox.set_semaphore(self.name.variable.get(), value)

    def start_over(self):
        self.pause()
        self.sandbox.reset()

    def open_command(self, name):
        """Called by the desktop when the user picks this service in the menu."""

    # ---------------------------------------------------------------- run ---
    def toggle_run(self):
        self.running = not self.running
        self.due = 1.0
        self.run_button.configure(text="Pause" if self.running else "Run")

    def pause(self):
        if self.running:
            self.toggle_run()

    def step(self, pid=None):
        self.pause()
        if not self.sandbox.step(pid):
            raise ValueError("No process can run. Create one, or continue or kill the ones that wait.")

    def _tick(self):
        """The timer of the CPU. The slider goes from 1 to 200 instructions in a second."""
        if self.running:
            self.due = min(self.due + 10 ** self.speed.get() * TICK_MS / 1000, 10)
            while self.due >= 1 and self.sandbox.step():
                self.due -= 1
        if self.message_until:
            self.message_until -= 1
        self.show()
        self.timer = self.after(TICK_MS, self._tick)

    def _closed(self, event):
        if event.widget is self:
            if self.timer:
                self.after_cancel(self.timer)
                self.timer = None
            hide_tip(self)
            self.sandbox.close()

    # --------------------------------------------------------------- show ---
    def _fill(self, table, rows):
        """Update a table without losing the selection. rows: id, values, tag"""
        for old in set(table.get_children()) - {row[0] for row in rows}:
            table.delete(old)
        for place, (key, values, tag) in enumerate(rows):
            values = tuple(str(value) for value in values)
            if not table.exists(key):
                table.insert("", place, iid=key, values=values, tags=(tag,))
                table.see(key)
                table.shown = {**getattr(table, "shown", {}), key: (values, tag)}
            elif table.shown.get(key) != (values, tag):
                table.item(key, values=values, tags=(tag,))
                table.shown[key] = (values, tag)

    def show(self):
        box = self.sandbox
        with box.lock:
            circle = box.cycle()
            processes = [(str(p.pid), (
                p.name, p.shown_state, f"waits for {p.waits_for.split()[1]}" if p.waits_for else p.next,
                "" if p.memory is None else short(p.memory, 24),
                p.round if p.repeat == FOREVER else f"{p.round}/{p.repeat}", ", ".join(box.holds(p))),
                "crashed" if p in circle else p.shown_state) for p in box.processes]
            shared = []
            for name, text in sorted(box.files.items()):
                should, owner = box.expected.get(name), box.holder.get(name)
                wrong = should is not None and text.strip() != str(should)
                shared.append((f"file:{name}", (
                    name, short(text, 30), "" if should is None else should, owner.name if owner else "",
                    ", ".join(p.name for p in box.waiting.get(("lock", name), []))), BAD if wrong else "file"))
            for name, value in sorted(box.semaphores.items()):
                shared.append((f"semaphore:{name}", (
                    f"{name} (semaphore)", value, "", "",
                    ", ".join(p.name for p in box.waiting.get(("wait", name), []))), "semaphore"))
            events = [e for e in box.events if e.number > self.logged]
            restarted = not box.events and self.history.index("end-1c") != "1.0"
            text, kind = box.verdict()
        self._fill(self.table, processes)
        self._fill(self.shared, shared)
        if events or restarted:
            self.history.configure(state="normal")
            if restarted:
                self.history.delete("1.0", "end")
            for event in events:
                self.history.insert("end", f"{event.who} {event.text}\n", event.kind)
                self.logged = event.number
            extra = int(self.history.index("end-1c").split(".")[0]) - 3000
            if extra > 0:
                self.history.delete("1.0", f"{extra}.0")
            self.history.configure(state="disabled")
            self.history.see("end")
        if not self.message_until:
            self.result.configure(text=text, fg=MUTED if kind == INFO else "white",
                                  bg={INFO: SOFT, GOOD: GREEN, BAD: RED}[kind])
        self._show_controls()

    def _show_controls(self):
        """Only offer what can be done with the selected process."""
        chosen = self.table.selection()
        process = next((p for p in self.sandbox.processes if chosen and str(p.pid) == chosen[0]), None)
        alive = process is not None and process.state not in ENDED
        for button, possible in ((self.step_one, alive and process.state != BLOCKED), (self.stop_button, alive),
                                 (self.kill_button, alive), (self.copy_button, process is not None)):
            button.state(["!disabled" if possible else "disabled"])
        self.stop_button.configure(text="Continue" if alive and process.stopped else "Stop")
