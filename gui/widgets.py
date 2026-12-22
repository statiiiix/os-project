"""Shared widgets: hover help and readable results."""
import tkinter as tk
from tkinter import font as tkfont, ttk

from .glossary import cell, field_help, field_label, table

PAPER, INK, MUTED = "#f8f7f4", "#24212e", "#615c6b"
NIGHT, LILAC, PLUM = "#211b32", "#c6b5ff", "#573da0"
CARD, LINE, GREEN, RED = "#ffffff", "#d8d2dd", "#1f7a4d", "#b3261e"
FONT, MONO = "Segoe UI", "Consolas"
ICON = "ⓘ"


def show_tip(widget, x, y, text):
    """Show an explanation near a screen position.

    It is placed inside the main window, because separate windows can open on
    another screen while the app is in full-screen mode.
    """
    root = widget.winfo_toplevel()
    tip = getattr(root, "help_tip", None)
    if tip is None or not tip.winfo_exists():
        tip = root.help_tip = tk.Label(root, bg=NIGHT, fg="white", font=(FONT, 13), justify="left",
                                       wraplength=320, padx=14, pady=10, highlightthickness=1,
                                       highlightbackground=LILAC)
    tip.configure(text=text)
    width, height = tip.winfo_reqwidth(), tip.winfo_reqheight()
    x, y = x - root.winfo_rootx() + 12, y - root.winfo_rooty() + 16
    if y + height > root.winfo_height() - 8:
        y -= height + 32                        # no room below, so go above
    tip.place(x=max(8, min(x, root.winfo_width() - width - 8)), y=max(8, y))
    tip.lift()


def hide_tip(widget):
    try:
        tip = getattr(widget.winfo_toplevel(), "help_tip", None)
        if tip is not None:
            tip.place_forget()
    except tk.TclError:                         # the window is closing
        pass


def help_icon(parent, text, size=14):
    """A small icon that explains something while the mouse or the keyboard focus is on it."""
    icon = tk.Label(parent, text=ICON, bg=parent["bg"], fg=PLUM, font=(FONT, size), cursor="question_arrow",
                    takefocus=True, highlightthickness=2, highlightbackground=parent["bg"], highlightcolor=PLUM)
    icon.help_text = text
    for event in ("<Enter>", "<Button-1>"):
        icon.bind(event, lambda e: show_tip(icon, e.x_root, e.y_root, icon.help_text))
    icon.bind("<FocusIn>", lambda e: show_tip(icon, icon.winfo_rootx() + icon.winfo_width() // 2,
                                              icon.winfo_rooty() + icon.winfo_height() // 2, icon.help_text))
    for event in ("<Leave>", "<FocusOut>", "<Destroy>"):
        icon.bind(event, lambda e: hide_tip(icon))
    return icon


class ResultView(tk.Frame):
    """Shows what a service returned as a table, a list of facts or a message."""

    def __init__(self, parent):
        super().__init__(parent, bg=PAPER)
        style = ttk.Style(self)
        style.configure("Result.Treeview", background=CARD, fieldbackground=CARD, foreground=INK,
                        rowheight=34, borderwidth=0, font=(FONT, 13))
        style.map("Result.Treeview", background=[("selected", "#e4dcf5")], foreground=[("selected", INK)])
        style.configure("Result.Treeview.Heading", background="#ece8f1", foreground=INK, relief="flat",
                        font=(FONT, 13, "bold"), padding=(8, 8))
        style.map("Result.Treeview.Heading", background=[("active", "#ddd5ea")])
        style.configure("Busy.Horizontal.TProgressbar", background=PLUM, troughcolor="#ece8f1", bordercolor=LINE,
                        lightcolor=PLUM, darkcolor=PLUM)

    def clear(self, message=""):
        hide_tip(self)
        for child in self.winfo_children():
            child.destroy()
        if message:
            self._line(message, MUTED)

    def busy(self, message):
        """Show that a service is still working."""
        self.clear(message)
        bar = ttk.Progressbar(self, mode="indeterminate", length=240, style="Busy.Horizontal.TProgressbar")
        bar.pack(anchor="w", pady=(10, 0))
        bar.start(50)

    def error(self, message):
        self.clear()
        box = tk.Frame(self, bg="#fbe9e7", highlightthickness=1, highlightbackground=RED, padx=16, pady=12)
        box.pack(fill="x")
        self._line("That did not work", RED, True, box)
        self._line(message, INK, False, box)

    def show(self, result, message=True):
        """``message`` is False for text the user asked to read, such as a file."""
        self.clear()
        if isinstance(result, dict) and result:
            self._facts(self, result)
        elif isinstance(result, (list, tuple)) and result and all(isinstance(r, dict) for r in result):
            self._table(result)
        elif isinstance(result, (list, tuple, dict)):
            self._text("\n".join(map(str, result)) or "Nothing to show.")
        elif message and "\n" not in str(result):
            box = tk.Frame(self, bg="#eaf5ef", highlightthickness=1, highlightbackground=GREEN, padx=16, pady=12)
            box.pack(fill="x")
            self._line("✓  " + ("Done." if result is None else str(result)), GREEN, True, box)
        else:
            self._text(str(result))

    def _line(self, text, color, bold=False, parent=None):
        line = tk.Label(parent or self, text=text, bg=(parent or self)["bg"], fg=color, anchor="w",
                        justify="left", font=(FONT, 14, "bold" if bold else "normal"))
        line.pack(fill="x")
        line.bind("<Configure>", lambda e: line.configure(wraplength=max(200, e.width - 8)))

    def _text(self, text):
        frame = tk.Frame(self, bg=CARD, highlightthickness=1, highlightbackground=LINE)
        frame.pack(fill="both", expand=True)
        box = tk.Text(frame, font=(MONO, 14), bg=CARD, fg=INK, relief="flat", wrap="word", height=3, width=1,
                      padx=16, pady=12, spacing1=3, spacing3=3, highlightthickness=0)
        bar = ttk.Scrollbar(frame, command=box.yview)
        box.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        box.pack(fill="both", expand=True)
        box.insert("1.0", text)
        box.configure(state="disabled")

    def _facts(self, parent, record):
        card = tk.Frame(parent, bg=CARD, highlightthickness=1, highlightbackground=LINE, padx=18, pady=10)
        card.pack(fill="x")
        facts = [(key, value) for key, value in record.items() if value not in (None, "")]
        rows = len(facts) if len(facts) <= 6 else (len(facts) + 1) // 2
        for i, (key, value) in enumerate(facts):
            row, left = i % rows, (i // rows) * 3
            tk.Label(card, text=field_label(key), bg=CARD, fg=MUTED, font=(FONT, 13)).grid(
                row=row, column=left, sticky="nw", pady=4)
            if field_help(key):
                help_icon(card, field_help(key), 13).grid(row=row, column=left + 1, sticky="nw", padx=(4, 18), pady=4)
            tk.Label(card, text=cell(key, value), bg=CARD, fg=INK, font=(FONT, 13, "bold"), justify="left",
                     anchor="w", wraplength=520 if rows == len(facts) else 240).grid(
                row=row, column=left + 2, sticky="nw", padx=(0, 40), pady=4)

    def _table(self, records):
        keys, rows = table(records)
        count = f"{len(rows)} result" + ("" if len(rows) == 1 else "s")
        tk.Label(self, text=f"{count}.  Select a row to see its details and what they mean.",
                 bg=PAPER, fg=MUTED, font=(FONT, 12), anchor="w").pack(fill="x", pady=(0, 6))
        frame = tk.Frame(self, bg=CARD, highlightthickness=1, highlightbackground=LINE)
        detail = tk.Frame(self, bg=PAPER)
        detail.pack(side="bottom", fill="x")
        frame.pack(fill="both", expand=True)
        grid = ttk.Treeview(frame, columns=keys, show="headings", style="Result.Treeview",
                            selectmode="browse", height=min(len(rows), 4))
        normal, bold = tkfont.Font(font=(FONT, 13)), tkfont.Font(font=(FONT, 13, "bold"))
        for i, key in enumerate(keys):
            heading = field_label(key) + (f"  {ICON}" if field_help(key) else "")
            grid.heading(key, text=heading, anchor="w")
            wide = max([bold.measure(heading)] + [normal.measure(row[i]) for row in rows]) + 28
            grid.column(key, width=min(wide, 360), minwidth=min(wide, 360), anchor="w", stretch=i == len(keys) - 1)
        for i, row in enumerate(rows):
            grid.insert("", "end", iid=str(i), values=row, tags=("odd",) if i % 2 else ())
        grid.tag_configure("odd", background="#f7f5fa")
        down = ttk.Scrollbar(frame, command=grid.yview)
        across = ttk.Scrollbar(frame, command=grid.xview, orient="horizontal")
        grid.configure(yscrollcommand=down.set, xscrollcommand=across.set)
        down.pack(side="right", fill="y")
        across.pack(side="bottom", fill="x")
        grid.pack(fill="both", expand=True)

        def hover(event):
            text = ""
            if grid.identify_region(event.x, event.y) == "heading":
                text = field_help(grid.column(grid.identify_column(event.x), "id"))
            if text:
                show_tip(grid, event.x_root, event.y_root, text)
            else:
                hide_tip(grid)

        def details(event):
            for child in detail.winfo_children():
                child.destroy()
            if grid.selection():
                detail.configure(pady=8)
                self._facts(detail, records[int(grid.selection()[0])])

        def enter(event):
            if not grid.selection():            # so that the arrow keys have a row to start from
                grid.focus("0")
                grid.selection_set("0")

        grid.bind("<FocusIn>", enter)
        grid.bind("<Motion>", hover)
        grid.bind("<Leave>", lambda e: hide_tip(grid))
        grid.bind("<<TreeviewSelect>>", details)
