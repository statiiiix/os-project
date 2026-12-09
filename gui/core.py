"""Command registry and the single session owned by a running console."""
import inspect
import json
import shlex
from dataclasses import dataclass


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
    if kind in (int, "int"):
        return int(value)
    if kind in (float, "float"):
        return float(value)
    if kind in (bool, "bool"):
        if value.lower() not in ("true", "false"):
            raise ValueError(f"{field.name} expects true or false.")
        return value.lower() == "true"
    return value


def display(result):
    if result is None:
        return "Done."
    if isinstance(result, (list, dict, tuple)):
        return json.dumps(result, indent=2, default=str, ensure_ascii=False)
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
        result = cmd.function(**args)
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
        words = shlex.split(line)
        if not words:
            return ""
        name, *args = words
        if name == "help":
            return "\n".join(self.usage(n) for n in self.available_commands()) + "\nPasswords are prompted privately."
        self.check(name)
        fields = self.commands[name].fields
        public = [f for f in fields if not secret(f)]
        if len(args) > len(public) or any(f.default is f.empty for f in public[len(args):]):
            raise ValueError(f"Usage: {self.usage(name)}")
        values = {f.name: v for f, v in zip(public, args)}
        for f in fields:
            if secret(f):
                values[f.name] = prompt(f.name)
        return self.invoke(name, values)
