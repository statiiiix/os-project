"""Command registry and the single session owned by a running console."""
import inspect
import shlex
from dataclasses import dataclass

from . import catalog
from .glossary import CHOICES, cell, field_help, field_label, table

TABLE_WIDTH = 130      # wider tables are printed as one block per record


SECURITY_CALLS = {
    "login": "sys_login", "logout": "sys_logout", "whoami": "sys_get_current_user",
    "adduser": "sys_create_user", "deluser": "sys_delete_user",
    "passwd": "sys_change_password", "chmod": "sys_chmod", "seclogs": "sys_get_security_logs",
}
ADMIN_COMMANDS = {"adduser", "deluser", "chmod", "seclogs"}


def secret(field):
    return any(word in field.name.lower() for word in ("password", "passwd", "pwd"))


def convert(field, value):
    kind = field.annotation
    if kind is inspect.Parameter.empty and field.default is not inspect.Parameter.empty:
        kind = type(field.default)
    for number, names, example in ((int, (int, "int"), "a whole number, such as 5"),
                                   (float, (float, "float"), "a number, such as 0.5")):
        if kind in names:
            try:
                return number(value)
            except ValueError:
                raise ValueError(f"{field_label(field.name)} must be {example}.") from None
    if kind in (bool, "bool"):
        if value.lower() not in ("true", "false"):
            raise ValueError(f"{field_label(field.name)} must be true or false.")
        return value.lower() == "true"
    return value


def pairs(record):
    width = max((len(field_label(key)) for key in record), default=0)
    lines = []
    for key, value in record.items():
        first, *more = cell(key, value).split("\n")
        lines.append(f"{field_label(key):<{width}}   {first}")
        lines += [" " * (width + 3) + text for text in more]
    return "\n".join(lines)


def display(result):
    """Turn what a service returns into readable text for the terminal."""
    if result is None:
        return "Done."
    if isinstance(result, dict):
        return pairs(result) or "Nothing to show."
    if isinstance(result, (list, tuple)):
        if not result:
            return "Nothing to show."
        if not all(isinstance(item, dict) for item in result):
            return "\n".join(cell("", item) for item in result)
        keys, rows = table(result)
        rows.insert(0, [field_label(key) for key in keys])
        widths = [max(len(row[i]) for row in rows) for i in range(len(keys))]
        if sum(widths) + 3 * len(widths) > TABLE_WIDTH:
            return "\n\n".join(pairs(item) for item in result)
        rows.insert(1, ["-" * width for width in widths])
        return "\n".join("   ".join(f"{text:<{w}}" for text, w in zip(row, widths)).rstrip() for row in rows)
    return str(result)


@dataclass
class Command:
    function: object
    fields: list
    session_field: object
    admin_only: bool


class Console:
    def __init__(self, security):
        self.commands = {}
        self.apps = {}
        self.app_commands = {}
        self.panels = {}        # live panels of the dashboard: {title: function(session_id)}
        self.feeds = []         # functions(session_id, after_event_id) that return new events
        self.described = {}     # what services tell about their own commands, see describe()
        self.result = None      # what the last command returned, before formatting
        self.session_id = None
        self.username = None
        self.role = None
        self.security = security
        for name, method in SECURITY_CALLS.items():
            self.register(name, getattr(security, method), admin_only=name in ADMIN_COMMANDS)

    def register(self, name, function, *, admin_only=False):
        if name in self.commands or name in {"help", "gui", "exit"}:
            raise ValueError(f"Command already exists: {name}")
        fields = list(inspect.signature(function).parameters.values())
        if any(f.kind not in (f.POSITIONAL_OR_KEYWORD, f.KEYWORD_ONLY) for f in fields):
            raise ValueError(f"{name} needs a wrapper with named parameters.")
        session = None
        if name != "login":
            session = next((f for f in fields if f.name == "session_id"), None)
            if session is None:
                raise ValueError(f"{name} needs a session_id parameter.")
            fields.remove(session)
        self.commands[name] = Command(function, fields, session, admin_only)

    def register_app(self, name, icon, color, build, commands=()):
        """Add a screen to the window. ``build(parent)`` returns its Qt widget.

        ``commands`` are done in this screen, so they get no form of their own. The window
        calls the widget's ``close()`` when the session ends, so that it can stop its work.
        """
        if name in self.apps:
            raise ValueError(f"App already exists: {name}")
        self.apps[name] = (icon, color, build)
        self.app_commands.update(dict.fromkeys(commands, name))

    def registerPanel(self, title, function):
        """Add a live panel to the dashboard. See gui/dashboard.py for what the function returns."""
        if title in self.panels:
            raise ValueError(f"Panel already exists: {title}")
        self.panels[title] = function

    def registerFeed(self, function):
        """Add a source of events to "What's happening" on the dashboard.

        The function gets the session and the last event id, and returns the newer events:
        [{"id", "time", "text", "level"}, ...].
        """
        self.feeds.append(function)

    def describe(self, name, title, group, about, choices=None, confirm=None):
        """A service can bring the texts of its own command, instead of listing it in catalog.py.

        ``choices`` gives the possible answers for a setting: {setting: list, or a function that returns one}.
        """
        self.described[name] = (title, group, about, choices or {}, confirm)

    def title(self, name):
        return self.described[name][0] if name in self.described else catalog.title(name)

    def about(self, name):
        return self.described[name][2] if name in self.described else catalog.about(name, self.commands[name].function)

    def grouped(self, names):
        """[(group, [command, ...]), ...], in the order of the menu."""
        names = list(names)
        groups = dict(catalog.grouped([name for name in names if name not in self.described]))
        for name in names:
            if name in self.described:
                groups.setdefault(self.described[name][1], []).append(name)
        order = list(catalog.GROUPS)
        return sorted(groups.items(), key=lambda item: order.index(item[0]) if item[0] in order else len(order))

    def choices(self, name, field):
        """The possible answers for a setting, or None if the user may type anything."""
        own = self.described[name][3].get(field) if name in self.described else None
        return list(own() if callable(own) else own) if own else CHOICES.get(field)

    def confirmation(self, name, values):
        """(question, what will happen) for a command that asks first, or None."""
        if name in catalog.CONFIRM:                     # these also tell which file or user it is about
            question, effect = catalog.CONFIRM[name]
            return question.format(**values), effect
        question = self.described[name][4] if name in self.described else None
        return (question, self.about(name)) if question else None

    def help(self):
        lines = []
        for group, names in ([("Start here", ["login"])] if self.session_id is None
                             else self.grouped(self.available_commands())):
            lines += [group.upper()] + [f"  {self.title(n):<24}{self.usage(n)}" for n in names] + [""]
        return "\n".join(lines) + ("<needed>  [optional]  Passwords are asked for privately.\n"
                                   "Type help and a command to have it explained, for example: help "
                                   + ("login" if self.session_id is None else "ls"))

    def explain(self, name):
        if name not in self.available_commands():
            raise ValueError(f"No command called {name}. Type help to list them.")
        command = self.commands[name]
        lines = [self.title(name).upper(), self.about(name), "", f"Type:  {self.usage(name)}"]
        for field in command.fields:
            lines += ["", f"  {field.name}", f"    {field_help(field.name) or field_label(field.name)}"]
            if self.choices(name, field.name):
                lines.append(f"    Choose from: {', '.join(self.choices(name, field.name))}")
            if field.default is not field.empty:
                lines.append(f"    If left out: {field.default}")
        return "\n".join(lines)

    def available_commands(self):
        if self.session_id is None:
            return ["login"]
        return [name for name, cmd in self.commands.items()
                if name != "login" and (not cmd.admin_only or self.role == "admin")]

    def current_role(self):
        lookup = getattr(self.security, "sys_get_current_role", None)
        if lookup:
            role = lookup(session_id=self.session_id)
        else:
            user = self.security.sys_get_current_user(session_id=self.session_id)
            role = user.get("role") if isinstance(user, dict) else getattr(user, "role", None)
        return role.strip().lower() if isinstance(role, str) else None

    def usage(self, name):
        parts = [name]
        for f in self.commands[name].fields:
            if not secret(f):
                parts.append(f"<{f.name}>" if f.default is f.empty else f"[{f.name}]")
        return " ".join(parts)

    def check(self, name):
        if name not in self.commands:
            raise ValueError("Unknown command. Type help to list commands.")
        if name == "login" and self.session_id is not None:
            raise ValueError("Log out before changing users.")
        if name != "login" and self.session_id is None:
            raise ValueError("Log in first.")
        if name not in self.available_commands():
            raise PermissionError("Administrator access required.")

    def invoke(self, name, values):
        self.check(name)
        cmd = self.commands[name]
        args = {}
        for f in cmd.fields:
            if f.name in values:
                args[f.name] = convert(f, values[f.name])
            elif f.default is f.empty:
                raise ValueError(f"Enter {f.name}.")
        if cmd.session_field:
            args["session_id"] = self.session_id
        result = self.result = cmd.function(**args)
        if name == "login":
            if result is None:
                raise ValueError("Login returned no session.")
            self.session_id = result
            self.username = values["username"]
            try:
                self.role = self.current_role()
            except Exception:
                self.role = None
                return f"Signed in as {self.username}. Role lookup failed. Basic services are available."
            return f"Signed in as {self.username}."
        if name == "logout":
            self.session_id = self.username = self.role = None
            return "Signed out."
        return display(result)

    def line(self, line, prompt):
        return self.prepare(line, prompt)()

    def prepare(self, line, prompt):
        """Check a typed command and ask for its passwords. Returns the function that runs it.

        The window uses this to ask on its own thread and run the service on another.
        """
        words = shlex.split(line)
        if not words:
            return lambda: ""
        name, *args = words
        if name == "help":
            return lambda: self.explain(args[0]) if args else self.help()
        self.check(name)
        fields = self.commands[name].fields
        public = [f for f in fields if not secret(f)]
        if len(args) > len(public) or any(f.default is f.empty for f in public[len(args):]):
            raise ValueError(f"Usage: {self.usage(name)}")
        values = {f.name: v for f, v in zip(public, args)}
        for f in fields:
            if secret(f):
                values[f.name] = prompt(f.name)
        return lambda: self.invoke(name, values)
