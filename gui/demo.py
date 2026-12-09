"""Disposable classroom fixture. All data disappears on exit."""
from secrets import token_urlsafe


class AuthenticationError(Exception):
    pass


class PermissionDeniedError(Exception):
    pass


class DemoSecurity:
    def __init__(self):
        self.users = {"admin": ("demo", "admin")}
        self.sessions = {}
        self.logs = []
        self.permissions = {}

    def sys_login(self, username, password):
        if username not in self.users or self.users[username][0] != password:
            raise AuthenticationError("Incorrect username or password.")
        token = token_urlsafe()
        self.sessions[token] = username
        self.logs.append(f"{username} signed in")
        return token

    def sys_get_current_user(self, session_id):
        if session_id not in self.sessions:
            raise AuthenticationError("Invalid session.")
        return self.sessions[session_id]

    def sys_get_current_role(self, session_id):
        user = self.sys_get_current_user(session_id)
        return self.users[user][1]

    def require_admin(self, session_id):
        if self.sys_get_current_role(session_id) != "admin":
            raise PermissionDeniedError("Administrator access required.")

    def sys_logout(self, session_id):
        self.logs.append(f"{self.sys_get_current_user(session_id)} signed out")
        del self.sessions[session_id]

    def sys_create_user(self, session_id, username, password, role="user"):
        self.require_admin(session_id)
        if not username or not password or username in self.users or role not in ("admin", "user"):
            raise ValueError("Use a new username, a password, and role admin or user.")
        self.users[username] = (password, role)
        self.logs.append(f"Created user {username}")

    def sys_delete_user(self, session_id, username):
        self.require_admin(session_id)
        if username == self.sessions[session_id] or username not in self.users:
            raise ValueError("Choose another existing user.")
        del self.users[username]
        self.sessions = {s: u for s, u in self.sessions.items() if u != username}
        self.logs.append(f"Deleted user {username}")

    def sys_change_password(self, session_id, old_password, new_password):
        username = self.sys_get_current_user(session_id)
        password, role = self.users[username]
        if password != old_password:
            raise AuthenticationError("Current password is incorrect.")
        if not new_password:
            raise ValueError("Enter a new password.")
        self.users[username] = (new_password, role)
        self.logs.append(f"{username} changed password")

    def sys_chmod(self, session_id, path, mode):
        self.require_admin(session_id)
        if len(mode) != 3 or any(digit not in "01234567" for digit in mode):
            raise ValueError("Enter a three-digit octal mode.")
        self.permissions[path] = mode
        self.logs.append(f"Changed simulated permissions for {path} to {mode}")

    def sys_get_security_logs(self, session_id):
        self.require_admin(session_id)
        return self.logs.copy()
