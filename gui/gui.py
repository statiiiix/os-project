"""Native desktop workspace for the OS simulator."""
import math
import tkinter as tk
from time import strftime
from tkinter import messagebox, simpledialog, ttk
from tkinter.scrolledtext import ScrolledText

from .core import secret


PAPER, INK, MUTED = "#f8f7f4", "#24212e", "#615c6b"
NIGHT, LILAC, PLUM = "#211b32", "#c6b5ff", "#573da0"
FONT, MONO = "Segoe UI", "Consolas"
TITLES = {
    "login": "Sign in", "logout": "Sign out", "whoami": "Current user",
    "adduser": "Create user", "deluser": "Delete user", "passwd": "Change password",
    "chmod": "File permissions", "seclogs": "Security logs",
}


def label(parent, text, size=10, color=INK, bold=False, **kwargs):
    return tk.Label(parent, text=text, bg=parent["bg"], fg=color, anchor="w",
                    font=(FONT, size, "bold" if bold else "normal"), **kwargs)


def draw_wave(event):
    """Draw a folded ribbon to fit the available canvas, including on resize."""
    canvas = event.widget
    w, h = event.width, event.height
    canvas.delete("all")
    for row in range(35):
        v = row / 34
        points = []
        for col in range(81):
            u = col / 80
            x = w * (-0.10 + 1.20 * u)
            y = h * (0.52 + 0.26 * math.sin(6.2*u - 2.5*v)
                     + 0.16 * math.cos(4.8*u + 3.5*v) + 0.25*(v - 0.5))
            points.extend((x, y))
        shade = f"#{int(119+114*v):02x}{int(91+111*v):02x}{int(183+66*v):02x}"
        canvas.create_line(points, fill=shade, width=1.5)


def open_window(console, title):
    root = tk.Tk()
    root.title(title)
    root.geometry("960x680")
    root.minsize(720, 600)
    root.configure(bg=PAPER)
    root.option_add("*Font", (FONT, 10))
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure("TEntry", padding=7, fieldbackground="white", bordercolor="#c6c0cd")
    style.map("TEntry", bordercolor=[("focus", PLUM)])
    style.configure("Action.TButton", background=PLUM, foreground="white", borderwidth=0,
                    font=(FONT, 10, "bold"), padding=(14, 7))
    style.map("Action.TButton", background=[("pressed", "#412b80"), ("active", "#694db5")])

    root.attributes("-fullscreen", True)
    bar = tk.Frame(root, bg=NIGHT, padx=12, pady=5)
    bar.pack(fill="x")
    label(bar, "Team OS", 12, "white", True).pack(side="left")
    status = label(bar, "", 10, LILAC)
    status.pack(side="left", padx=12)
    clock = label(bar, "", 10, "white")
    clock.pack(side="right", padx=10)

    def tick():
        clock.configure(text=strftime("%H:%M"))
        root.after(1000, tick)

    def set_fullscreen(enabled):
        root.attributes("-fullscreen", enabled)
        screen_button.configure(text="Exit full screen" if enabled else "Full screen")

    def toggle_screen(event=None):
        set_fullscreen(not root.attributes("-fullscreen"))

    ttk.Button(bar, text="Close desktop", command=root.destroy).pack(side="right")
    screen_button = ttk.Button(bar, text="Exit full screen", command=toggle_screen)
    screen_button.pack(side="right", padx=5)
    root.bind("<Escape>", lambda event: set_fullscreen(False))
    root.bind("<F11>", toggle_screen)
    tick()

    desk = tk.Frame(root, bg=NIGHT)
    desk.pack(fill="both", expand=True)
    wallpaper = tk.Canvas(desk, bg="#302442", highlightthickness=0)
    wallpaper.place(relwidth=1, relheight=1)
    wallpaper.bind("<Configure>", draw_wave)
    workspace = tk.Frame(desk, bg=PAPER, highlightthickness=1,
                         highlightbackground="#79668c")
    rail = tk.Frame(workspace, bg=NIGHT)
    rail.pack(side="left", fill="y")
    rail.pack_propagate(False)
    label(rail, "Team OS", 21, "white", True).pack(anchor="w", padx=20, pady=(22, 0))
    if title.endswith("(demo)"):
        label(rail, "Demo environment", 10, LILAC).pack(anchor="w", padx=21)
    wave = tk.Canvas(rail, bg=NIGHT, height=120, highlightthickness=0)
    wave.bind("<Configure>", draw_wave)
    wave.pack(fill="x", pady=8)
    catalog = tk.Frame(rail, bg=NIGHT)
    label(catalog, "Services", 11, LILAC, True).pack(anchor="w", padx=18, pady=(0, 6))
    nav = ttk.Treeview(catalog, show="tree", selectmode="browse", style="Services.Treeview")
    style.configure("Services.Treeview", background=NIGHT, fieldbackground=NIGHT,
                    foreground="white", rowheight=32, borderwidth=0, font=(FONT, 10))
    style.map("Services.Treeview", background=[("selected", "#493c64")],
              foreground=[("selected", "white")])
    nav.column("#0", width=140, minwidth=60)
    scroll = ttk.Scrollbar(catalog, command=nav.yview)
    nav.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    nav.pack(fill="both", expand=True, padx=(6, 0))

    main = tk.Frame(workspace, bg=PAPER, padx=24, pady=18)
    main.pack(fill="both", expand=True)
    path = label(main, "", 10, MUTED)
    path.pack(anchor="w")
    headline = label(main, "", 25, INK, True)
    headline.pack(anchor="w", pady=(2, 10))
    form = tk.Frame(main, bg=PAPER)
    form.pack(fill="x")
    entries = {}
    active = None
    view = "login"
    terminal_visible = tk.BooleanVar(value=False)

    def select(name):
        nonlocal active
        active = name
        headline.config(text=TITLES.get(name, name))
        path.config(text="Account access" if name == "login" else f"Services   /   {name}")
        entries.clear()
        for child in form.winfo_children():
            child.destroy()
        form.columnconfigure(1, weight=1)
        for i, field in enumerate(console.commands[name].fields):
            caption = field.name.replace("_", " ").capitalize()
            label(form, caption).grid(row=i, column=0, sticky="w", padx=(0, 12))
            entry = ttk.Entry(form, show="•" if secret(field) else "")
            entry.grid(row=i, column=1, sticky="ew", pady=3)
            if field.default is not field.empty:
                entry.insert(0, str(field.default))
            entry.bind("<Return>", lambda e: run_form())
            entries[field.name] = entry
        button = ttk.Button(form, text="Sign in" if name == "login" else f"Run {name}",
                            style="Action.TButton", command=run_form)
        button.grid(row=len(entries), column=1, sticky="w", pady=(10, 4))
        if name == "login":
            if entries:
                next(iter(entries.values())).focus_set()
        else:
            nav.selection_set(name)
            nav.see(name)

    def show_terminal():
        login_page = console.session_id is None and not terminal_visible.get()
        if view != "terminal":
            path.pack_configure(pady=(40 if login_page else 0, 0))
        if terminal_visible.get():
            terminal.pack(fill="both", expand=True, pady=(10, 0))
            toggle.configure(text="Hide terminal")
        else:
            terminal.pack_forget()
            toggle.configure(text="Open terminal")

    def open_app(app):
        nonlocal view
        view = app
        launcher.place_forget()
        workspace.place_forget()
        if app == "desktop":
            launcher.place(relx=.5, rely=.47, anchor="center")
            return
        workspace.place(relx=.5, rely=.5, relwidth=.94, relheight=.92, anchor="center")
        if app == "terminal":
            rail.pack_forget()
            for widget in (path, form, controls, demo_hint):
                widget.pack_forget()
            headline.configure(text="Terminal")
            terminal_visible.set(True)
            show_terminal()
            line.focus_set()
        else:
            rail.pack(side="left", fill="y", before=main)
            path.pack(anchor="w", before=headline)
            form.pack(fill="x", after=headline)
            controls.pack(fill="x", after=form, pady=(14, 0))
            refresh_form(app == "services")

    def refresh_form(signed_in):
        demo_hint.pack_forget()
        if not signed_in and title.endswith("(demo)"):
            demo_hint.pack(before=controls, anchor="w", pady=(10, 0))
        select("whoami" if signed_in else "login")
        terminal_visible.set(signed_in)
        show_terminal()

    def refresh_session():
        signed_in = console.session_id is not None
        rail.configure(width=214 if signed_in else 256)
        wave.configure(height=92 if signed_in else 240)
        account = f"{console.username} · {console.role}" if console.role else console.username
        status.configure(text=f"●  {account}" if signed_in else "○  Signed out")
        nav.delete(*nav.get_children())
        if signed_in:
            for name in console.available_commands():
                nav.insert("", "end", iid=name, text=TITLES.get(name, name))
            catalog.pack(fill="both", expand=True)
        else:
            catalog.pack_forget()
        for child in dock.winfo_children():
            child.configure(state="normal" if signed_in else "disabled")
        open_app("desktop" if signed_in else "login")

    def run(name, action):
        previous = console.session_id
        try:
            result = action()
        except Exception as exc:
            messagebox.showerror("Command failed", str(exc), parent=root)
            return
        output.configure(state="normal")
        if previous != console.session_id:
            output.delete("1.0", "end")
            line.delete(0, "end")
            refresh_session()
        output.insert("end", name + "\n", "command")
        output.insert("end", result + "\n\n")
        output.see("end")
        output.configure(state="disabled")
        if console.session_id is not None and view != "desktop":
            terminal_visible.set(True)
            show_terminal()

    def run_form():
        values = {key: entry.get() for key, entry in entries.items()}
        for field in console.commands[active].fields:
            if secret(field):
                entries[field.name].delete(0, "end")
        run(active, lambda: console.invoke(active, values))

    def choose(event):
        selected = nav.selection()
        if console.session_id is not None and selected and selected[0] != active:
            select(selected[0])

    nav.bind("<<TreeviewSelect>>", choose)
    demo_hint = label(main, "Demo login   ·   admin  /  demo", 10, PLUM)
    controls = tk.Frame(main, bg=PAPER)
    controls.pack(fill="x", pady=(14, 0))
    tk.Frame(controls, bg="#d8d2dd", height=1).pack(fill="x", pady=(0, 8))
    toggle = ttk.Checkbutton(controls, variable=terminal_visible, command=show_terminal)
    toggle.pack(anchor="w")
    terminal = tk.Frame(main, bg="#292434", padx=12, pady=10)
    label(terminal, "Terminal", 11, "white", True).pack(anchor="w")
    input_row = tk.Frame(terminal, bg="#383143", padx=8, pady=4)
    input_row.pack(side="bottom", fill="x", pady=(4, 0))
    label(input_row, "❯", 12, LILAC, True).pack(side="left")
    line = tk.Entry(input_row, font=(MONO, 11), bg=input_row["bg"], fg="white",
                    insertbackground="white", relief="flat", width=8)
    line.pack(side="left", fill="x", expand=True, padx=6)
    output = ScrolledText(terminal, state="disabled", height=3, width=1, wrap="word",
                          bg=terminal["bg"], fg="#f2edf6", font=(MONO, 10), relief="flat",
                          takefocus=False, selectbackground="#65517c")
    output.tag_configure("command", foreground=LILAC, font=(MONO, 10, "bold"))
    output.pack(fill="both", expand=True, pady=(8, 0))

    def prompt(field):
        value = simpledialog.askstring("Password", field.replace("_", " "), show="*", parent=root)
        if value is None:
            raise ValueError("Command cancelled.")
        return value

    def submit(event=None):
        command = line.get().strip()
        line.delete(0, "end")
        if command:
            # Display only a recognized command name; arguments can contain private data.
            name = command.split()[0]
            run(name if name in console.commands or name == "help" else "Command",
                lambda: console.line(command, prompt))

    ttk.Button(input_row, text="Execute", command=submit, style="Action.TButton").pack(side="right")
    line.bind("<Return>", submit)
    dock = tk.Frame(root, bg=NIGHT, pady=6)
    dock.pack(side="bottom", fill="x", before=desk)
    launcher = tk.Frame(desk, bg=NIGHT, padx=28, pady=22)
    label(launcher, "Desktop", 25, "white", True).pack(anchor="w", pady=(0, 14))
    tiles = tk.Frame(launcher, bg=NIGHT)
    tiles.pack()
    for app, caption, icon, color in (
        ("terminal", "Terminal", ">_", "#413c68"),
        ("services", "System services", "≡", "#34565b"),
    ):
        tk.Button(tiles, text=f"{icon}\n{caption}", command=lambda a=app: open_app(a),
                  bg=color, fg="white", activebackground=PLUM, activeforeground="white",
                  font=(FONT, 14, "bold"), relief="flat", cursor="hand2",
                  width=14, height=3).pack(side="left", padx=4)
    def sign_out():
        run("logout", lambda: console.invoke("logout", {}))

    for caption, action in (("Desktop", lambda: open_app("desktop")),
                            ("Terminal", lambda: open_app("terminal")),
                            ("System services", lambda: open_app("services")),
                            ("Sign out", sign_out)):
        ttk.Button(dock, text=caption, command=action).pack(side="left", padx=(8, 0))
    refresh_session()
    root.mainloop()
