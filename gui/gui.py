"""Native desktop workspace for the OS simulator."""
import math
import re
import tkinter as tk
from concurrent.futures import ThreadPoolExecutor
from time import strftime
from tkinter import messagebox, simpledialog, ttk

from .catalog import CONFIRM, OPEN_AT_ONCE, OPEN_AT_ONCE_ADMIN, about, grouped, title as command_title
from .core import secret
from .glossary import CHOICES, field_help, field_label
from .widgets import FONT, INK, LILAC, MONO, MUTED, NIGHT, PAPER, PLUM, ResultView, help_icon, hide_tip




def label(parent, text, size=10, color=INK, bold=False, **kwargs):
    return tk.Label(parent, text=text, bg=parent["bg"], fg=color, anchor="w",
                    font=(FONT, size, "bold" if bold else "normal"), **kwargs)


# Results that are text to read, not a message that something was done.
READ_ONLY = {"ls", "cat", "stat"}
BUSY_AFTER = 200        # ms before a running service shows that it is working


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
    style.configure("Form.TCheckbutton", background=PAPER, foreground=INK, font=(FONT, 13))
    style.map("Form.TCheckbutton", background=[("active", PAPER)])
    style.configure("Action.TButton", background=PLUM, foreground="white", borderwidth=0,
                    font=(FONT, 13, "bold"), padding=(18, 8))
    style.map("Action.TButton", background=[("disabled", "#ddd5ea"), ("pressed", "#412b80"), ("active", "#694db5")],
              foreground=[("disabled", MUTED)])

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
                    foreground="white", rowheight=30, borderwidth=0, font=(FONT, 12), indent=12)
    style.map("Services.Treeview", background=[("selected", "#493c64")],
              foreground=[("selected", "white")])
    nav.tag_configure("group", foreground=LILAC, font=(FONT, 12, "bold"))
    nav.column("#0", width=190, minwidth=60)
    scroll = ttk.Scrollbar(catalog, command=nav.yview)
    nav.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")
    nav.pack(fill="both", expand=True, padx=(6, 0))

    main = tk.Frame(workspace, bg=PAPER, padx=24, pady=18)
    main.pack(fill="both", expand=True)
    path = label(main, "", 12, MUTED)
    path.pack(anchor="w")
    headline = label(main, "", 25, INK, True)
    headline.pack(anchor="w", pady=(2, 10))
    form = tk.Frame(main, bg=PAPER)
    form.pack(fill="x")
    entries = {}
    active = None
    view = "login"
    screens = {}            # open apps added by the services
    terminal_visible = tk.BooleanVar(value=False)
    jobs = ThreadPoolExecutor(max_workers=1)    # services run here, one at a time and in order
    pending = []            # (job, what to do with its result), oldest first
    polling = False
    form_id = 0             # changes with every form, so that a late result is not shown on another one
    waiting = None          # the form_id of the form that is running now
    action_button = None
    first_field = None
    account = ""
    clicked = ""            # the part of the menu that was clicked, or "" after a key

    def select(name, focus=True):
        """Show the form of a service. ``focus`` moves the keyboard to it."""
        nonlocal active, form_id, action_button, first_field
        active = name
        form_id += 1
        first_field = None
        hide_tip(root)
        headline.config(text=command_title(name))
        path.config(text="Account access" if name == "login" else f"In the terminal, type:  {console.usage(name)}")
        entries.clear()
        for child in form.winfo_children():
            child.destroy()
        form.columnconfigure(2, weight=1)
        command = console.commands[name]
        label(form, about(name, command.function), 14, MUTED).grid(row=0, column=0, columnspan=3,
                                                                  sticky="w", pady=(0, 10))
        has_screen = name in console.app_commands
        for i, field in enumerate([] if has_screen else command.fields, 1):
            label(form, field_label(field.name), 13).grid(row=i, column=0, sticky="w")
            if field_help(field.name):
                help_icon(form, field_help(field.name)).grid(row=i, column=1, padx=(5, 16))
            start = "" if field.default is field.empty else str(field.default)
            if field.annotation in (bool, "bool"):
                value = tk.StringVar(form, start.lower() or "false")
                widget = ttk.Checkbutton(form, text="Yes", variable=value, onvalue="true", offvalue="false",
                                         style="Form.TCheckbutton")
            elif field.name in CHOICES:
                value = tk.StringVar(form, start or CHOICES[field.name][0])
                widget = ttk.Combobox(form, textvariable=value, values=CHOICES[field.name], state="readonly",
                                      font=(FONT, 13), width=18)
            else:
                value = tk.StringVar(form, start)
                widget = ttk.Entry(form, textvariable=value, show="•" if secret(field) else "", font=(FONT, 13),
                                   width=18 if field.annotation in (int, "int") else 60)
            widget.grid(row=i, column=2, sticky="w" if name != "login" else "ew", pady=4)
            widget.bind("<Return>", lambda e: run_form())
            entries[field.name] = value
            if i == 1:
                first_field = widget
        caption = ("Show again" if name in OPEN_AT_ONCE | OPEN_AT_ONCE_ADMIN
                   else f"Open {command_title(name)}" if has_screen else command_title(name))
        press = (lambda: open_service(name)) if has_screen else run_form
        action_button = ttk.Button(form, text=caption, style="Action.TButton", command=press)
        action_button.bind("<Return>", lambda e: press())
        action_button.grid(
            row=len(entries) + 1, column=2 if entries else 0, columnspan=3, sticky="w", pady=(10, 4))
        if name != "login":
            nav.selection_set(name)
            nav.focus(name)
            nav.see(name)
            at_once = name in OPEN_AT_ONCE or (name in OPEN_AT_ONCE_ADMIN and console.role == "admin")
            result_view.clear("" if at_once or has_screen else "The result will appear here.")
            if at_once:
                run_form()
        if focus:
            focus_form()

    def focus_form():
        (first_field or action_button).focus_set()

    def show_terminal():
        """The terminal has its own app. The sign-in page can also open it."""
        login_page = console.session_id is None and not terminal_visible.get()
        if view != "terminal":
            path.pack_configure(pady=(40 if login_page else 0, 0))
        if terminal_visible.get():
            terminal.pack(fill="both", expand=True, pady=(10, 0))
            toggle.configure(text="Hide terminal")
        else:
            terminal.pack_forget()
            toggle.configure(text="Open terminal")

    def open_app(app, focus=True):
        nonlocal view
        view = app
        hide_tip(root)
        launcher.place_forget()
        workspace.place_forget()
        for screen in screens.values():
            screen.pack_forget()
        if app == "desktop":
            launcher.place(relx=.5, rely=.47, anchor="center")
            return
        if app in console.apps:
            if app not in screens:
                screens[app] = console.apps[app][2](workspace)
                screens[app].bind("<<PageChanged>>", lambda e: mark_page())
            main.pack_forget()
            workspace.place(relx=.5, rely=.5, relwidth=.97, relheight=.96, anchor="center")
            screens[app].pack(side="right", fill="both", expand=True)
            fit_menu()
            mark_page()
            return
        main.pack(fill="both", expand=True)
        workspace.place(relx=.5, rely=.5, relwidth=.94, relheight=.92, anchor="center")
        if app == "terminal":
            rail.pack_forget()
            for widget in (path, form, controls, demo_hint, result_view):
                widget.pack_forget()
            headline.configure(text="Terminal")
            terminal_visible.set(True)
            show_terminal()
            line.focus_set()
        else:
            rail.pack(side="left", fill="y", before=main)
            path.pack(anchor="w", before=headline)
            form.pack(fill="x", after=headline)
            if app == "services":
                controls.pack_forget()
                result_view.pack(fill="both", expand=True, after=form, pady=(14, 0))
            else:
                result_view.pack_forget()
                controls.pack(fill="x", after=form, pady=(14, 0))
            refresh_form(app == "services", focus)

    def fit_menu(event=None):
        """Keep the menu beside an app, unless the window is too narrow for both."""
        if view in screens:
            if workspace.winfo_width() >= 1160 or workspace.winfo_width() == 1:
                rail.pack(side="left", fill="y", before=screens[view])
            else:
                rail.pack_forget()

    def mark_page():
        """Highlight the open page of an app in the menu."""
        page = getattr(screens.get(view), "command", None)
        if page and nav.exists(page) and nav.selection() != (page,):
            nav.selection_set(page)
            nav.focus(page)
            nav.see(page)

    workspace.bind("<Configure>", fit_menu)

    def refresh_form(signed_in, focus=True):
        demo_hint.pack_forget()
        if not signed_in and title.endswith("(demo)"):
            demo_hint.pack(before=controls, anchor="w", pady=(10, 0))
        terminal_visible.set(False)
        show_terminal()
        select(active if signed_in and active in console.available_commands() else
               "whoami" if signed_in else "login", focus)

    def show_status(working=False):
        status.configure(text=account + ("   ·   Working…" if working else ""))

    def refresh_session():
        nonlocal account
        signed_in = console.session_id is not None
        rail.configure(width=264 if signed_in else 256)
        wave.configure(height=92 if signed_in else 240)
        user = f"{console.username} · {console.role}" if console.role else console.username
        account = f"●  {user}" if signed_in else "○  Signed out"
        show_status()
        while screens:
            screens.popitem()[1].destroy()
        nav.delete(*nav.get_children())
        if signed_in:
            for group, names in grouped(console.available_commands()):
                parent = nav.insert("", "end", iid=f"group:{group}", text=group, open=True, tags="group")
                for name in names:
                    nav.insert(parent, "end", iid=name, text=command_title(name))
            catalog.pack(fill="both", expand=True)
        else:
            catalog.pack_forget()
        for child in dock.winfo_children():
            child.configure(state="normal" if signed_in else "disabled")
        open_app("desktop" if signed_in else "login")

    def write_terminal(name, text, failed=False):
        """Add a command and its result, with colors for headings and problems."""
        output.configure(state="normal")
        output.insert("end", f"❯ {name}\n", "command")
        lines = text.split("\n")
        for i, row in enumerate(lines):
            under = lines[i + 1] if i + 1 < len(lines) else ""
            tag = ("error" if failed or re.match(r"!\s+\d|RESULT: PROBLEM", row)
                   else "wait" if re.match(r"~\s+\d", row)
                   else "good" if re.match(r"\+\s+\d|RESULT: OK", row)
                   else "rule" if re.fullmatch(r"[- ]*-[- ]*", row)
                   else "heading" if re.fullmatch(r"-[- ]*", under) or (len(row) > 3 and row.isupper())
                   else "text")
            output.insert("end", row + "\n", tag)
        output.see("end")
        output.configure(state="disabled")

    def poll():
        """Collect finished services. Only this thread may touch the window."""
        nonlocal polling
        polling = False
        try:
            while pending and pending[0][0].done():
                job, finish = pending.pop(0)
                finish(*job.result())
        finally:
            start_polling()

    def start_polling():
        nonlocal polling
        if pending and not polling:
            polling = True
            root.after(30, poll)

    def run(name, action, form_used=None):
        """Run a service on another thread, so that the window keeps responding."""

        def work():
            before = console.session_id
            console.result = None
            try:
                text, error = action(), None
            except Exception as exc:
                text, error = "", str(exc)
            return text, error, console.result, before != console.session_id

        def on_page():
            return view == "services" and form_used in (None, form_id)

        def finish(text, error, result, new_session):
            nonlocal waiting
            show_status()
            if waiting is not None and waiting == form_used:
                waiting = None
                if form_used == form_id:
                    action_button.state(["!disabled"])
            if error is not None:
                if on_page():
                    result_view.error(error)
                elif view == "login" and not terminal_visible.get():
                    messagebox.showerror("Could not sign in", error, parent=root)
                else:
                    write_terminal(name, error, failed=True)
                return
            if new_session:
                output.configure(state="normal")
                output.delete("1.0", "end")
                line.delete(0, "end")
                refresh_session()
            write_terminal(name, text)
            if on_page() and console.session_id is not None:
                result_view.show(result, message=name not in READ_ONLY)

        def show_busy():
            if not job.done():
                show_status(working=True)
                if on_page():
                    result_view.busy("Working… If you leave this page, the result will be in the Terminal.")

        job = jobs.submit(work)
        pending.append((job, finish))
        root.after(BUSY_AFTER, show_busy)
        start_polling()

    def run_form():
        nonlocal waiting
        if waiting == form_id:                          # it is already running
            return
        name = active
        fields = console.commands[name].fields
        values = {key: value.get() for key, value in entries.items()}
        for field in fields:
            if secret(field):
                entries[field.name].set("")
        # Only the text of a file may be left empty.
        missing = next((field for field in fields if field.default is field.empty and field.name != "text"
                        and not values[field.name].strip()), None)
        if missing is None and name in CONFIRM:
            question, effect = CONFIRM[name]
            if not messagebox.askokcancel(command_title(name), question.format(**values), detail=effect,
                                          icon="warning", default="cancel", parent=root):
                return

        def action():
            if missing is not None:
                raise ValueError(f"Please fill in: {field_label(missing.name)}")
            return console.invoke(name, values)

        waiting = form_id
        action_button.state(["disabled"])
        run(name, action, form_id)

    def open_service(name, focus=True):
        """Open a service from the menu, in its own app if it has one."""
        nonlocal active
        if name in console.app_commands:
            app = console.app_commands[name]
            if view != app:
                open_app(app)
            if getattr(screens[app], "command", None) != name and hasattr(screens[app], "open_command"):
                screens[app].open_command(name)
            if focus:
                root.update_idletasks()
                screens[app].tk_focusNext().focus_set()
        elif view in screens:                           # leave the app for a normal service
            active = name
            open_app("services", focus)
        elif name != active:
            select(name, focus)
        elif focus:
            focus_form()

    def choose(event):
        """Show the chosen service. With the arrow keys, the keyboard stays in the menu."""
        selected = nav.selection()
        if console.session_id is None or not selected:
            return
        name = selected[0]
        if name.startswith("group:"):
            if clicked:
                if "indicator" not in clicked:          # Tk opens and closes it for the small arrow
                    nav.item(name, open=not nav.item(name, "open"))
                if view in screens:
                    mark_page()
                else:
                    nav.selection_set(active)
        elif name == active and view not in screens:    # selected by the program
            return
        elif clicked or view in screens or name not in console.app_commands:
            open_service(name, focus=bool(clicked) and name not in console.app_commands)
        else:
            select(name, focus=False)                   # Enter opens the app

    def press_enter(event):
        nonlocal clicked
        clicked = ""
        name = nav.focus()
        if name and not name.startswith("group:"):      # Tk opens and closes groups
            open_service(name)
            return "break"

    def note_click(event):
        nonlocal clicked
        clicked = str(nav.identify_element(event.x, event.y)) or "row"

    def note_key(event):
        nonlocal clicked
        clicked = ""

    nav.bind("<Button-1>", note_click)
    nav.bind("<KeyPress>", note_key)
    nav.bind("<Return>", press_enter)
    nav.bind("<<TreeviewSelect>>", choose)
    demo_hint = label(main, "Demo login   ·   admin  /  demo", 10, PLUM)
    controls = tk.Frame(main, bg=PAPER)
    controls.pack(fill="x", pady=(14, 0))
    tk.Frame(controls, bg="#d8d2dd", height=1).pack(fill="x", pady=(0, 8))
    toggle = ttk.Checkbutton(controls, variable=terminal_visible, command=show_terminal)
    toggle.pack(anchor="w")
    result_view = ResultView(main)
    terminal = tk.Frame(main, bg="#1d1929", padx=16, pady=12)
    label(terminal, "Type a command and press Enter.   help  lists them all.   help ls  explains one.",
          13, LILAC).pack(anchor="w")
    input_row = tk.Frame(terminal, bg="#383143", padx=12, pady=8)
    input_row.pack(side="bottom", fill="x", pady=(10, 0))
    label(input_row, "❯", 16, LILAC, True).pack(side="left")
    line = tk.Entry(input_row, font=(MONO, 15), bg=input_row["bg"], fg="white", highlightthickness=0,
                    insertbackground="white", relief="flat", width=8)
    line.pack(side="left", fill="x", expand=True, padx=10)
    style.configure("Dark.Vertical.TScrollbar", background="#4a4159", troughcolor=terminal["bg"],
                    bordercolor=terminal["bg"], arrowcolor=LILAC, lightcolor="#4a4159", darkcolor="#4a4159")
    style.map("Dark.Vertical.TScrollbar", background=[("active", "#65517c"), ("disabled", terminal["bg"])])
    paper = tk.Frame(terminal, bg=terminal["bg"])
    paper.pack(fill="both", expand=True, pady=(8, 0))
    output = tk.Text(paper, state="disabled", height=3, width=1, wrap="word", bg=terminal["bg"], fg="#f2edf6",
                     font=(MONO, 14), relief="flat", takefocus=False, highlightthickness=0,
                     selectbackground="#65517c", spacing1=2, spacing3=2)
    output_bar = ttk.Scrollbar(paper, command=output.yview, style="Dark.Vertical.TScrollbar")
    output.configure(yscrollcommand=output_bar.set)
    output_bar.pack(side="right", fill="y")
    output.pack(fill="both", expand=True)
    output.tag_configure("command", foreground=LILAC, font=(MONO, 15, "bold"), spacing1=20, spacing3=6)
    output.tag_configure("heading", foreground="#ffffff", font=(MONO, 14, "bold"))
    for tag, color in (("text", "#dcd5e6"), ("rule", "#65517c"), ("error", "#ff9d94"),
                       ("wait", "#ffc46b"), ("good", "#7fdcab")):
        output.tag_configure(tag, foreground=color)

    def prompt(field):
        value = simpledialog.askstring("Password", field_label(field), show="*", parent=root)
        if value is None:
            raise ValueError("Command cancelled.")
        return value

    def submit(event=None):
        if pending:                                     # keep the text until the last command is done
            return
        command = line.get().strip()
        line.delete(0, "end")
        if command:
            # Display only a recognized command name; arguments can contain private data.
            name = command.split()[0]
            name = name if name in console.commands or name == "help" else "Command"
            try:
                action = console.prepare(command, prompt)   # passwords are asked for here
            except Exception as exc:
                write_terminal(name, str(exc), failed=True)
            else:
                run(name, action)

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
        *((name, name, icon, color) for name, (icon, color, build) in console.apps.items()),
    ):
        # ttk, because macOS ignores the background color of tk.Button.
        look = f"{app}.Tile.TButton"
        style.configure(look, background=color, foreground="white", borderwidth=0, anchor="center",
                        justify="center", font=(FONT, 16, "bold"), padding=(12, 20), width=16)
        style.map(look, background=[("pressed", PLUM), ("active", "#7a5fc7")],
                  foreground=[("disabled", "white")])
        ttk.Button(tiles, text=f"{icon}\n{caption}", style=look, cursor="hand2",
                   command=lambda a=app: open_app(a)).pack(side="left", padx=6)

    def sign_out():
        run("logout", lambda: console.invoke("logout", {}))

    for caption, action in (("Desktop", lambda: open_app("desktop")),
                            ("Terminal", lambda: open_app("terminal")),
                            ("System services", lambda: open_app("services")),
                            *((name, lambda a=name: open_app(a)) for name in console.apps),
                            ("Sign out", sign_out)):
        ttk.Button(dock, text=caption, command=action).pack(side="left", padx=(8, 0))
    def cancel_timers(event):
        if event.widget is root:
            for timer in root.tk.splitlist(root.tk.call("after", "info")):
                root.after_cancel(timer)

    root.bind("<Destroy>", cancel_timers)
    refresh_session()
    try:
        root.mainloop()
    finally:
        jobs.shutdown(cancel_futures=True)      # let a running service end before the session does
