# OS simulator interfaces

From the folder containing `gui`, run `python -m gui cli --demo` for the terminal or `python -m gui gui --demo` for the window. The terminal uses only the Python standard library. The window needs Qt: `python -m pip install PySide6-Essentials`. The disposable demo starts with username `admin` and password `demo`.

## Try both interfaces in one session

1. Start the demo terminal. Enter `login admin` and type the password at the private prompt.
2. Enter `gui` to open the window. In the menu, open **My account**, then **Current user**. The result should be `admin`. Press **F11** for full screen and **Esc** to leave it.
3. Open **Terminal** in the menu and enter `adduser student`. Choose a password when prompted. Run `seclogs` to see the result of creating the account.
4. Click **Sign out** at the bottom of the menu, then close the window. Enter `whoami` in the original terminal to see that logout applied there too.
5. Enter `login student`, then `seclogs` to see the demo's administrator permission error. Enter `exit` to finish.

The terminal pauses while its window is open. The window also has its own terminal. All three entry points dispatch through the same console object. Starting the program twice creates two independent sessions.

**Sign out** returns you to the login screen, where you can sign in with another account. Demo accounts created during this run are available until the process exits. The service menu and terminal `help` use the same role filter. Admins can create and delete users, change file permissions, and view security logs. Both roles can see their own identity, change their own password, and sign out.

## Use the window without a mouse

In the menu, the up and down arrows move between services, the right and left arrows open and close a group, and **Enter** goes into the chosen page. **Ctrl+F** (**Cmd+F** on a Mac) searches the services. **Tab** reaches every field and ⓘ icon, and an icon shows its explanation while it has the focus. In the terminal, the up arrow brings back earlier commands.

Services run one at a time in the background, so the window keeps responding. To make a form ask before it runs, add its command to `CONFIRM` in `gui/catalog.py`.

## Connect Afifi's security module

Place the team's importable `security.py` next to the `gui` directory and run `python -m gui gui` or `python -m gui cli`. Use `--security package.module` for another module path. The demo requires an explicit `--demo`.

The interface calls `sys_login(username, password)` and retains the returned session ID in memory. The other seven calls receive that ID as the named argument `session_id`. The command names and system calls are mapped in `core.py`. Parameters come from each function's signature. Password parameters use private prompts. Type `help` for public arguments, and quote strings with spaces. Use forward slashes for simulated paths on the command line.

If security is a class instance, expose its bound methods through a small adapter module and pass that module to `--security`. The expected logout function is `sys_logout(session_id)`. Service exceptions, including authentication and permission errors, appear as a terminal error or as a red message in the window.

To enable admin controls, expose `sys_get_current_role(session_id)` returning `"admin"` or `"user"`, or return a record with a `role` field from `sys_get_current_user`. A username alone grants basic access. Service modules still enforce permissions on every call. When registering a new admin-only service, pass `admin_only=True` to `console.register`.

## Connect another teammate's service

Create a team module exposing `register(console)`. For example, once Aya provides a read function with the signature `sys_read_file(session_id, path)`, an integration module named `team_services.py` could contain:

```python
from file_management import sys_read_file

def register(console):
    console.register("read", sys_read_file)
```

Run `python -m gui cli --services team_services`. The registered command appears in the terminal help and in the menu. Use this hook for scheduling, IPC, synchronization, memory, I/O, files, and AI as those APIs arrive. Register only user-facing operations. For functions that accept structured data or use a different session argument, supply a wrapper with named fields that parses the input and forwards the session. Fields support strings and annotated integers, floats, and booleans. Service modules are responsible for authorization.

To give a command a readable name and description, add it to `gui/catalog.py`, or let the service do it with `console.describe(name, title, group, about, choices, confirm)`. To explain a setting or a result (the ⓘ icons), add it to `gui/glossary.py`. To add a live panel to the Dashboard, call `console.registerPanel(title, function)`, and for events `console.registerFeed(function)`; `gui/dashboard.py` tells what they return. To add a whole screen, call `console.register_app(name, icon, color, build)`, where `build(parent)` returns a Qt widget and `icon` is a name from `gui/theme.py` or one character. The window calls the widget's `close()` when the session ends. `sync.py` is an example.

## Where the look is defined

Colors, fonts, icons and the style sheet are in `gui/theme.py`. Buttons, switches, tables, dialogs and results are in `gui/widgets.py`. Use those in a new screen, and it looks like the rest.
