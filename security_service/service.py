"""Core OS Security Service (Service #12 — Afifi).

Provides simulated OS kernel system calls for:
- User authentication & session management
- Secure salted password storage (bcrypt / scrypt fallback)
- Role-Based Access Control (RBAC) & Unix-style resource permissions
- Multithreaded session/lockout monitoring & thread-safe event streaming
- Integration hooks for GUI/CLI (Joe), File Mgmt (Aya), Sync & AI (Ahmed),
  CPU/IPC (Layan), Memory (Habiba), and I/O (Youmna).
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable

from .exceptions import (
    AccountLockedError,
    AuthenticationError,
    PermissionDeniedError,
    ResourceNotFoundError,
    UserAlreadyExistsError,
    UserNotFoundError,
    WeakPasswordError,
)
from .password_utils import (
    PasswordAssessment,
    assess_password_strength,
    generate_session_token,
    hash_password,
    verify_password,
)
from .permissions import (
    ACTION_TO_BIT,
    ADMIN_ONLY_KERNEL_ACTIONS,
    VALID_ROLES,
    check_triad_allows,
    normalize_permissions,
    normalize_resource_path,
    parent_path,
    permissions_to_octal,
    role_satisfies,
)
from .storage import SecurityStorage

logger = logging.getLogger("os_sim.security")


@dataclass
class Session:
    """Represents an active authenticated user session in the OS."""
    session_id: str
    username: str
    role: str
    login_time: float
    last_activity: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "username": self.username,
            "role": self.role,
            "login_time": self.login_time,
            "last_activity": self.last_activity,
        }


class SecurityService:
    """Centralized OS Kernel Security Service.

    All teammates call into a single shared instance of this class.
    """

    def __init__(
        self,
        db_path: str = "security.db",
        *,
        lock: Any | None = None,
        default_admin_user: str = "admin",
        default_admin_password: str = "Admin@123",
        session_timeout_sec: float = 1800.0,
        max_failed_attempts: int = 5,
        lockout_duration_sec: float = 300.0,
        monitor_interval_sec: float = 2.0,
        bcrypt_rounds: int = 12,
        enforce_password_strength: bool = False,
        start_monitor: bool = True,
        enable_ai_monitor: bool = False,
        ai_auto_lock: bool = True,
        ai_auto_revoke: bool | None = None,
    ) -> None:
        self._lock = lock if lock is not None else threading.RLock()
        self._storage = SecurityStorage(db_path=db_path, lock=self._lock)
        self._sessions: dict[str, Session] = {}
        self._event_queue: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=5000)
        self._subscribers: list[Callable[[dict[str, Any]], None]] = []

        self.session_timeout_sec = float(session_timeout_sec)
        self.max_failed_attempts = int(max_failed_attempts)
        self.lockout_duration_sec = float(lockout_duration_sec)
        self.monitor_interval_sec = float(monitor_interval_sec)
        self.bcrypt_rounds = int(bcrypt_rounds)
        self.enforce_password_strength = bool(enforce_password_strength)
        self._ai_auto_revoke = ai_auto_lock if ai_auto_revoke is None else bool(ai_auto_revoke)

        self._stop_event = threading.Event()
        self._monitor_thread: threading.Thread | None = None
        self._ai_monitor: Any | None = None

        self._seed_defaults(default_admin_user, default_admin_password)

        if start_monitor:
            self._start_background_monitor()

        if enable_ai_monitor:
            self.start_ai_monitor(auto_lock=ai_auto_lock, auto_revoke=self._ai_auto_revoke)

    # ------------------------------------------------------------------
    # Lifecycle & Context Manager
    # ------------------------------------------------------------------
    def __enter__(self) -> SecurityService:
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.shutdown()

    def _seed_defaults(self, admin_user: str, admin_password: str) -> None:
        """Ensure a root admin account and core OS directories exist on first boot."""
        with self._lock:
            if self._storage.count_admins() == 0:
                pw_hash = hash_password(admin_password, rounds=self.bcrypt_rounds)
                self._storage.create_user(admin_user, pw_hash, "admin")
                self._emit_event(
                    event_type="SYSTEM_INIT",
                    username=admin_user,
                    details=f"Seeded default admin account '{admin_user}'.",
                    success=True,
                )

            # Seed default virtual OS directories if missing
            defaults = [
                ("/", admin_user, "rwxr-xr-x", "dir"),
                ("/system", admin_user, "rwxr-xr--", "dir"),
                ("/home", admin_user, "rwxr-xr-x", "dir"),
                ("/shared", admin_user, "rwxrwxr-x", "dir"),
                ("/tmp", admin_user, "rwxrwxrwx", "dir"),
            ]
            for path, owner, perms, rtype in defaults:
                if self._storage.get_resource(path) is None:
                    self._storage.upsert_resource(path, owner, perms, rtype)

    def _start_background_monitor(self) -> None:
        self._monitor_thread = threading.Thread(
            target=self._monitor_loop,
            name="SecurityMonitorThread",
            daemon=True,
        )
        self._monitor_thread.start()

    def _monitor_loop(self) -> None:
        """Background thread: expires idle sessions and unlocks timed-out accounts."""
        while not self._stop_event.wait(self.monitor_interval_sec):
            try:
                self.run_maintenance_cycle()
            except Exception as exc:  # pragma: no cover - defensive daemon guard
                logger.exception("SecurityMonitorThread error: %s", exc)

    def run_maintenance_cycle(self) -> dict[str, list[str]]:
        """Run one pass of session timeout expiration and account unlock checks."""
        now = time.time()
        expired_sessions: list[str] = []
        unlocked_users: list[str] = []

        with self._lock:
            for sid, sess in list(self._sessions.items()):
                if (now - sess.last_activity) >= self.session_timeout_sec:
                    del self._sessions[sid]
                    expired_sessions.append(sid)
                    self._emit_event(
                        event_type="SESSION_EXPIRED",
                        username=sess.username,
                        session_id=sid,
                        details="Session expired due to inactivity.",
                        success=True,
                    )

            unlocked_users = self._storage.unlock_expired_accounts(now)
            for uname in unlocked_users:
                self._emit_event(
                    event_type="ACCOUNT_AUTO_UNLOCKED",
                    username=uname,
                    details="Temporary lockout period elapsed.",
                    success=True,
                )

        return {"expired_sessions": expired_sessions, "unlocked_users": unlocked_users}

    def start_ai_monitor(
        self,
        *,
        auto_lock: bool = True,
        auto_revoke: bool | None = None,
        **kwargs: Any,
    ) -> Any:
        """Start the optional multithreaded AI Anomaly Detection monitor."""
        from .ai_monitor import AISecurityMonitor

        effective_revoke = auto_lock if auto_revoke is None else auto_revoke
        with self._lock:
            if self._ai_monitor is not None and self._ai_monitor.is_running:
                return self._ai_monitor
            self._ai_monitor = AISecurityMonitor(
                self, auto_lock=auto_lock, auto_revoke=effective_revoke, **kwargs
            )
            self._ai_monitor.start()
            return self._ai_monitor

    def stop_ai_monitor(self) -> None:
        with self._lock:
            if self._ai_monitor is not None:
                self._ai_monitor.stop()
                self._ai_monitor = None

    def shutdown(self) -> None:
        """Stop background threads and close storage cleanly."""
        self.stop_ai_monitor()
        self._stop_event.set()
        if self._monitor_thread is not None and self._monitor_thread.is_alive():
            self._monitor_thread.join(timeout=2.0)
        self._storage.close()

    # ------------------------------------------------------------------
    # Event Streaming & Audit Logging (for Ahmed's AI & Joe's Logs UI)
    # ------------------------------------------------------------------
    def get_event_queue(self) -> queue.Queue[dict[str, Any]]:
        """Return thread-safe real-time queue of security events (for Ahmed's AI)."""
        return self._event_queue

    def subscribe_events(self, callback: Callable[[dict[str, Any]], None]) -> None:
        """Register a listener callback notified on every security event."""
        with self._lock:
            self._subscribers.append(callback)

    def _emit_event(
        self,
        *,
        event_type: str,
        username: str | None = None,
        session_id: str | None = None,
        resource: str | None = None,
        action: str | None = None,
        success: bool = True,
        details: str = "",
        risk_score: float = 0.0,
    ) -> dict[str, Any]:
        event = {
            "timestamp": time.time(),
            "event_type": event_type,
            "username": username,
            "session_id": session_id,
            "resource": resource,
            "action": action,
            "success": success,
            "details": details,
            "risk_score": float(risk_score),
        }
        event["id"] = self._storage.add_log(event)

        # Non-blocking push to real-time AI queue (drop oldest if full)
        try:
            self._event_queue.put_nowait(dict(event))
        except queue.Full:
            try:
                self._event_queue.get_nowait()
                self._event_queue.put_nowait(dict(event))
            except queue.Empty:
                pass

        # Notify live subscribers (e.g., Joe's GUI live log viewer)
        for cb in list(self._subscribers):
            try:
                cb(dict(event))
            except Exception as exc:
                logger.warning("Security event subscriber raised error: %s", exc)

        return event

    # ------------------------------------------------------------------
    # Internal Session Validation
    # ------------------------------------------------------------------
    def _validate_session(self, session_id: str) -> Session:
        if not session_id or not isinstance(session_id, str):
            raise AuthenticationError("Missing or invalid session ID. Please log in first.")

        with self._lock:
            sess = self._sessions.get(session_id)
            if sess is None:
                raise AuthenticationError("Session is invalid or has expired. Please log in again.")

            now = time.time()
            if (now - sess.last_activity) >= self.session_timeout_sec:
                del self._sessions[session_id]
                self._emit_event(
                    event_type="SESSION_EXPIRED",
                    username=sess.username,
                    session_id=session_id,
                    details="Session timed out before system call.",
                    success=False,
                )
                raise AuthenticationError("Session expired due to inactivity. Please log in again.")

            # Check if account was locked mid-session (e.g., by admin or AI alert)
            user = self._storage.get_user(sess.username)
            if user is None or user["is_locked"]:
                del self._sessions[session_id]
                raise AccountLockedError(f"Account '{sess.username}' is locked or unavailable.")

            # Keep role synced in case admin updated it mid-session
            sess.role = user["role"]
            sess.last_activity = now
            return sess

    def _validate_password_policy(self, password: str) -> PasswordAssessment:
        assessment = assess_password_strength(password)
        if self.enforce_password_strength and assessment.rating == "weak":
            reasons = " ".join(assessment.feedback)
            raise WeakPasswordError(
                f"Password too weak (score {assessment.score}/100). {reasons}"
            )
        return assessment

    # ==================================================================
    # SIMULATED SYSTEM CALLS: AUTHENTICATION & USER MANAGEMENT (Joe)
    # ==================================================================
    def sys_assess_password(self, password: str) -> dict[str, Any]:
        """Helper syscall so Joe's GUI/CLI can show real-time password strength."""
        res = assess_password_strength(password)
        return {
            "score": res.score,
            "rating": res.rating,
            "entropy_bits": res.entropy_bits,
            "feedback": res.feedback,
        }

    def sys_login(self, username: str, password: str) -> dict[str, Any]:
        """Authenticate a user and return a new active session dict."""
        if not username or not password:
            raise AuthenticationError("Username and password are required.")

        clean_user = username.strip()
        with self._lock:
            user = self._storage.get_user(clean_user)
            if user is None:
                self._emit_event(
                    event_type="LOGIN_FAILED",
                    username=clean_user,
                    action="login",
                    success=False,
                    details="Unknown username.",
                )
                raise AuthenticationError("Invalid username or password.")

            # Auto-unlock if temporary lock has expired
            now = time.time()
            if user["is_locked"]:
                if user["locked_until"] is not None and now >= user["locked_until"]:
                    self._storage.unlock_user(clean_user)
                    user["is_locked"] = 0
                else:
                    remaining = (
                        max(1, int(user["locked_until"] - now))
                        if user["locked_until"] is not None
                        else None
                    )
                    msg = (
                        f"Account '{clean_user}' is temporarily locked. Try again in {remaining}s."
                        if remaining is not None
                        else f"Account '{clean_user}' is locked. Contact an administrator."
                    )
                    self._emit_event(
                        event_type="LOGIN_BLOCKED_LOCKED",
                        username=clean_user,
                        action="login",
                        success=False,
                        details=msg,
                    )
                    raise AccountLockedError(msg)

            if not verify_password(password, user["password_hash"]):
                attempts, now_locked = self._storage.record_login_failure(
                    clean_user, self.max_failed_attempts, self.lockout_duration_sec
                )
                details = (
                    f"Invalid password (attempt {attempts}/{self.max_failed_attempts}). "
                    + ("Account locked." if now_locked else "")
                ).strip()
                self._emit_event(
                    event_type="ACCOUNT_LOCKED" if now_locked else "LOGIN_FAILED",
                    username=clean_user,
                    action="login",
                    success=False,
                    details=details,
                )
                if now_locked:
                    raise AccountLockedError(
                        f"Too many failed login attempts. Account '{clean_user}' locked "
                        f"for {int(self.lockout_duration_sec)} seconds."
                    )
                raise AuthenticationError("Invalid username or password.")

            # Password verified — create session
            self._storage.record_login_success(clean_user)
            sid = generate_session_token(24)
            sess = Session(
                session_id=sid,
                username=clean_user,
                role=user["role"],
                login_time=now,
                last_activity=now,
            )
            self._sessions[sid] = sess
            self._emit_event(
                event_type="LOGIN_SUCCESS",
                username=clean_user,
                session_id=sid,
                action="login",
                success=True,
                details=f"Logged in with role '{user['role']}'.",
            )
            return sess.to_dict()

    def sys_logout(self, session_id: str) -> bool:
        """Terminate an active user session."""
        with self._lock:
            sess = self._sessions.pop(session_id, None)
            if sess is None:
                return False
            self._emit_event(
                event_type="LOGOUT",
                username=sess.username,
                session_id=session_id,
                action="logout",
                success=True,
                details="User logged out.",
            )
            return True

    def sys_get_current_user(self, session_id: str) -> dict[str, Any]:
        """Return metadata for the currently authenticated session (CLI `whoami`)."""
        sess = self._validate_session(session_id)
        return sess.to_dict()

    def sys_list_users(self, admin_session: str) -> list[dict[str, Any]]:
        """Return all user accounts (without password hashes). Admin only."""
        self.sys_require_role(admin_session, "admin")
        return self._storage.list_users()

    def sys_list_sessions(self, admin_session: str) -> list[dict[str, Any]]:
        """Return all currently active sessions. Admin only."""
        self.sys_require_role(admin_session, "admin")
        with self._lock:
            return [s.to_dict() for s in self._sessions.values()]

    def sys_create_user(
        self,
        admin_session: str,
        username: str,
        password: str,
        role: str = "user",
    ) -> bool:
        """Create a new OS user account and register their home directory. Admin only."""
        admin = self._validate_session(admin_session)
        self.sys_require_role(admin_session, "admin")

        clean_user = username.strip()
        clean_role = role.strip().lower()
        if not clean_user or "/" in clean_user or " " in clean_user:
            raise ValueError("Username must be non-empty and cannot contain spaces or '/'.")
        if clean_role not in VALID_ROLES:
            raise ValueError(f"Invalid role '{role}'. Must be one of: {list(VALID_ROLES)}")

        self._validate_password_policy(password)

        with self._lock:
            if self._storage.get_user(clean_user) is not None:
                raise UserAlreadyExistsError(f"User '{clean_user}' already exists.")

            pw_hash = hash_password(password, rounds=self.bcrypt_rounds)
            self._storage.create_user(clean_user, pw_hash, clean_role)
            # Provision private home directory owned by the new user
            self._storage.upsert_resource(f"/home/{clean_user}", clean_user, "rwx------", "dir")
            self._emit_event(
                event_type="USER_CREATED",
                username=admin.username,
                session_id=admin_session,
                resource=clean_user,
                action="create_user",
                success=True,
                details=f"Created user '{clean_user}' with role '{clean_role}'.",
            )
            return True

    def sys_delete_user(self, admin_session: str, username: str) -> bool:
        """Delete a user account and revoke their active sessions. Admin only."""
        admin = self._validate_session(admin_session)
        self.sys_require_role(admin_session, "admin")

        clean_user = username.strip()
        with self._lock:
            target = self._storage.get_user(clean_user)
            if target is None:
                raise UserNotFoundError(f"User '{clean_user}' does not exist.")
            if target["role"] == "admin" and self._storage.count_admins() <= 1:
                raise PermissionDeniedError("Cannot delete the last remaining admin account.")

            # Revoke any active sessions of the deleted user
            for sid, sess in list(self._sessions.items()):
                if sess.username == clean_user:
                    del self._sessions[sid]

            self._storage.delete_user(clean_user)
            self._emit_event(
                event_type="USER_DELETED",
                username=admin.username,
                session_id=admin_session,
                resource=clean_user,
                action="delete_user",
                success=True,
                details=f"Deleted user '{clean_user}'.",
            )
            return True

    def sys_change_role(self, admin_session: str, username: str, new_role: str) -> bool:
        """Change a user's RBAC role. Admin only."""
        admin = self._validate_session(admin_session)
        self.sys_require_role(admin_session, "admin")

        clean_user = username.strip()
        clean_role = new_role.strip().lower()
        if clean_role not in VALID_ROLES:
            raise ValueError(f"Invalid role '{new_role}'. Must be one of: {list(VALID_ROLES)}")

        with self._lock:
            target = self._storage.get_user(clean_user)
            if target is None:
                raise UserNotFoundError(f"User '{clean_user}' does not exist.")
            if target["role"] == "admin" and clean_role != "admin" and self._storage.count_admins() <= 1:
                raise PermissionDeniedError("Cannot demote the last remaining admin account.")

            self._storage.update_user_role(clean_user, clean_role)
            self._emit_event(
                event_type="ROLE_CHANGED",
                username=admin.username,
                session_id=admin_session,
                resource=clean_user,
                action="change_role",
                success=True,
                details=f"Changed role of '{clean_user}' from '{target['role']}' to '{clean_role}'.",
            )
            return True

    def sys_unlock_user(self, admin_session: str, username: str) -> bool:
        """Manually unlock a locked user account. Admin only."""
        admin = self._validate_session(admin_session)
        self.sys_require_role(admin_session, "admin")

        clean_user = username.strip()
        with self._lock:
            if self._storage.get_user(clean_user) is None:
                raise UserNotFoundError(f"User '{clean_user}' does not exist.")
            self._storage.unlock_user(clean_user)
            self._emit_event(
                event_type="ACCOUNT_UNLOCKED",
                username=admin.username,
                session_id=admin_session,
                resource=clean_user,
                action="unlock_user",
                success=True,
                details=f"Admin unlocked account '{clean_user}'.",
            )
            return True

    def sys_change_password(
        self, session_id: str, old_password: str, new_password: str
    ) -> bool:
        """Allow an authenticated user to change their own password."""
        sess = self._validate_session(session_id)
        self._validate_password_policy(new_password)

        with self._lock:
            user = self._storage.get_user(sess.username)
            if user is None or not verify_password(old_password, user["password_hash"]):
                self._emit_event(
                    event_type="PASSWORD_CHANGE_FAILED",
                    username=sess.username,
                    session_id=session_id,
                    action="change_password",
                    success=False,
                    details="Current password verification failed.",
                )
                raise AuthenticationError("Current password is incorrect.")

            new_hash = hash_password(new_password, rounds=self.bcrypt_rounds)
            self._storage.update_password_hash(sess.username, new_hash)
            self._emit_event(
                event_type="PASSWORD_CHANGED",
                username=sess.username,
                session_id=session_id,
                action="change_password",
                success=True,
                details="Password updated successfully.",
            )
            return True

    # ==================================================================
    # SIMULATED SYSTEM CALLS: ACCESS CONTROL (Aya, Layan, Habiba, Youmna)
    # ==================================================================
    def sys_require_role(self, session_id: str, required_role: str) -> bool:
        """1-line RBAC guard for admin/user-only operations (Habiba, Layan, Youmna)."""
        sess = self._validate_session(session_id)
        req = required_role.strip().lower()
        if not role_satisfies(sess.role, req):
            self._emit_event(
                event_type="PERMISSION_DENIED",
                username=sess.username,
                session_id=session_id,
                resource=f"role:{req}",
                action="require_role",
                success=False,
                details=f"Role '{sess.role}' cannot perform '{req}'-only operation.",
            )
            raise PermissionDeniedError(
                f"Access Denied: This action requires '{req}' privileges (current role: '{sess.role}')."
            )
        return True

    def sys_check_permission(self, session_id: str, resource: str, action: str) -> bool:
        """Primary access control syscall called by File Mgmt, CPU, Memory, and I/O.

        Returns True if permitted; logs and raises PermissionDeniedError if denied.
        """
        sess = self._validate_session(session_id)
        norm_res = normalize_resource_path(resource)
        norm_action = action.strip().lower()

        if norm_action not in ACTION_TO_BIT:
            raise ValueError(f"Unknown action '{action}'.")

        allowed = False
        reason = ""

        with self._lock:
            # 1. Admin/root has full access to all OS resources
            if sess.role == "admin":
                allowed = True
                reason = "Admin privilege granted."
            else:
                # 2. Check explicit resource registration (files, folders, devices, processes)
                res_record = self._storage.get_resource(norm_res)
                if res_record is not None:
                    is_owner = res_record["owner"] == sess.username
                    allowed = check_triad_allows(
                        res_record["permissions"],
                        is_owner=is_owner,
                        role=sess.role,
                        action=norm_action,
                    )
                    if not allowed:
                        reason = (
                            f"Permission '{res_record['permissions']}' owned by "
                            f"'{res_record['owner']}' denies '{norm_action}' for "
                            f"user '{sess.username}' ({sess.role})."
                        )
                else:
                    # 3. Kernel subsystem checks (CPU / Memory / Process / IPC / I/O)
                    subsystem = norm_res.split(":")[0].lower()
                    if subsystem in ADMIN_ONLY_KERNEL_ACTIONS:
                        if norm_action in ADMIN_ONLY_KERNEL_ACTIONS[subsystem]:
                            allowed = False
                            reason = f"'{norm_action}' on '{subsystem}' requires admin privileges."
                        elif sess.role == "guest" and ACTION_TO_BIT[norm_action] != "r":
                            allowed = False
                            reason = f"Guest users have read-only access to '{subsystem}'."
                        else:
                            allowed = True
                    # 4. Unregistered virtual file/directory path (e.g., creating a new file)
                    elif norm_res.startswith("/"):
                        allowed, reason = self._check_unregistered_path(sess, norm_res, norm_action)
                    # 5. Unregistered I/O device or named resource (e.g., "printer", "disk0")
                    else:
                        if norm_action in {"mount", "unmount", "reset", "clear", "delete", "lock", "unlock"}:
                            allowed = False
                            reason = f"'{norm_action}' on device/resource '{norm_res}' requires admin role."
                        elif sess.role == "guest" and ACTION_TO_BIT[norm_action] != "r":
                            allowed = False
                            reason = f"Guest cannot perform '{norm_action}' on '{norm_res}'."
                        else:
                            allowed = True

            if allowed:
                self._emit_event(
                    event_type="PERMISSION_GRANTED",
                    username=sess.username,
                    session_id=session_id,
                    resource=norm_res,
                    action=norm_action,
                    success=True,
                    details=reason or "Access granted.",
                )
                return True

            self._emit_event(
                event_type="PERMISSION_DENIED",
                username=sess.username,
                session_id=session_id,
                resource=norm_res,
                action=norm_action,
                success=False,
                details=reason,
            )
            raise PermissionDeniedError(
                f"Access Denied: User '{sess.username}' ({sess.role}) cannot "
                f"'{norm_action}' on '{norm_res}'. {reason}"
            )

    def _check_unregistered_path(
        self, sess: Session, norm_path: str, norm_action: str
    ) -> tuple[bool, str]:
        """Evaluate access for a file path not yet explicitly registered in the DB."""
        # Walk up parent directories to enforce enclosing folder ACLs
        cur = parent_path(norm_path)
        while cur is not None:
            parent_rec = self._storage.get_resource(cur)
            if parent_rec is not None:
                is_owner = parent_rec["owner"] == sess.username
                # Creating/writing/deleting inside a directory requires write permission on parent
                effective_action = "write" if ACTION_TO_BIT[norm_action] == "w" else norm_action
                if check_triad_allows(
                    parent_rec["permissions"],
                    is_owner=is_owner,
                    role=sess.role,
                    action=effective_action,
                ):
                    return True, f"Allowed by parent directory '{cur}'."
                return (
                    False,
                    f"Parent directory '{cur}' ({parent_rec['permissions']}, owner "
                    f"'{parent_rec['owner']}') denies '{effective_action}'.",
                )
            cur = parent_path(cur)

        # Fallback if no parent registered at all
        if sess.role == "guest" and ACTION_TO_BIT[norm_action] != "r":
            return False, "Guest users have read-only file access."
        return True, "Allowed by default path policy."

    def sys_register_resource(
        self,
        session_id: str,
        resource: str,
        permissions: str = "rwxr-x---",
        resource_type: str = "file",
    ) -> bool:
        """Register ownership and permissions for a newly created file, dir, or device."""
        sess = self._validate_session(session_id)
        norm_res = normalize_resource_path(resource)
        norm_perm = normalize_permissions(permissions)

        # Non-admin users must have permission to create at this location
        if sess.role != "admin":
            existing = self._storage.get_resource(norm_res)
            if existing is not None and existing["owner"] != sess.username:
                raise PermissionDeniedError(
                    f"Access Denied: Resource '{norm_res}' is already owned by '{existing['owner']}'."
                )
            if norm_res.startswith("/"):
                ok, reason = self._check_unregistered_path(sess, norm_res, "create")
                if not ok:
                    self._emit_event(
                        event_type="PERMISSION_DENIED",
                        username=sess.username,
                        session_id=session_id,
                        resource=norm_res,
                        action="register_resource",
                        success=False,
                        details=reason,
                    )
                    raise PermissionDeniedError(f"Access Denied: Cannot register '{norm_res}'. {reason}")

        with self._lock:
            self._storage.upsert_resource(norm_res, sess.username, norm_perm, resource_type)
            self._emit_event(
                event_type="RESOURCE_REGISTERED",
                username=sess.username,
                session_id=session_id,
                resource=norm_res,
                action="register",
                success=True,
                details=f"Owner='{sess.username}', perms='{norm_perm}' ({permissions_to_octal(norm_perm)}).",
            )
            return True

    def sys_chmod(self, session_id: str, resource: str, permissions: str) -> bool:
        """Change permissions on a resource (owner or admin only)."""
        sess = self._validate_session(session_id)
        norm_res = normalize_resource_path(resource)
        norm_perm = normalize_permissions(permissions)

        with self._lock:
            rec = self._storage.get_resource(norm_res)
            if rec is None:
                raise ResourceNotFoundError(f"Resource '{norm_res}' is not registered.")
            if sess.role != "admin" and rec["owner"] != sess.username:
                self._emit_event(
                    event_type="PERMISSION_DENIED",
                    username=sess.username,
                    session_id=session_id,
                    resource=norm_res,
                    action="chmod",
                    success=False,
                    details="Only the owner or an admin can change permissions.",
                )
                raise PermissionDeniedError(
                    f"Access Denied: Only owner '{rec['owner']}' or an admin can chmod '{norm_res}'."
                )

            self._storage.update_resource_permissions(norm_res, norm_perm)
            self._emit_event(
                event_type="CHMOD",
                username=sess.username,
                session_id=session_id,
                resource=norm_res,
                action="chmod",
                success=True,
                details=f"Permissions updated to '{norm_perm}' ({permissions_to_octal(norm_perm)}).",
            )
            return True

    def sys_chown(self, admin_session: str, resource: str, new_owner: str) -> bool:
        """Transfer ownership of a resource to another user. Admin only."""
        admin = self._validate_session(admin_session)
        self.sys_require_role(admin_session, "admin")
        norm_res = normalize_resource_path(resource)
        clean_owner = new_owner.strip()

        with self._lock:
            if self._storage.get_resource(norm_res) is None:
                raise ResourceNotFoundError(f"Resource '{norm_res}' is not registered.")
            if self._storage.get_user(clean_owner) is None:
                raise UserNotFoundError(f"User '{clean_owner}' does not exist.")
            self._storage.update_resource_owner(norm_res, clean_owner)
            self._emit_event(
                event_type="CHOWN",
                username=admin.username,
                session_id=admin_session,
                resource=norm_res,
                action="chown",
                success=True,
                details=f"Owner changed to '{clean_owner}'.",
            )
            return True

    def sys_rename_resource(
        self, old_path: str, new_path: str, session_id: str | None = None
    ) -> bool:
        """Sync permission records when File Management renames or moves a resource.

        Can be called as:
          - security.sys_rename_resource(old_path, new_path)  (after sys_check_permission)
          - security.sys_rename_resource(old_path, new_path, session_id=sid)
        """
        if session_id is not None:
            self.sys_check_permission(session_id, old_path, "rename")

        old_norm = normalize_resource_path(old_path)
        new_norm = normalize_resource_path(new_path)
        with self._lock:
            renamed = self._storage.rename_resource(old_norm, new_norm)
            if renamed:
                self._emit_event(
                    event_type="RESOURCE_RENAMED",
                    session_id=session_id,
                    resource=new_norm,
                    action="rename",
                    success=True,
                    details=f"Renamed resource metadata from '{old_norm}' to '{new_norm}'.",
                )
            return renamed

    def sys_remove_resource(self, resource: str, session_id: str | None = None) -> bool:
        """Remove permission metadata when File Management deletes a resource."""
        if session_id is not None:
            self.sys_check_permission(session_id, resource, "delete")

        norm_res = normalize_resource_path(resource)
        with self._lock:
            removed = self._storage.remove_resource(norm_res)
            if removed:
                self._emit_event(
                    event_type="RESOURCE_REMOVED",
                    session_id=session_id,
                    resource=norm_res,
                    action="delete",
                    success=True,
                    details=f"Removed resource metadata for '{norm_res}'.",
                )
            return removed

    def sys_list_resources(self, session_id: str) -> list[dict[str, Any]]:
        """List registered resources and their permissions (for Joe's Permissions tab)."""
        self._validate_session(session_id)
        resources = self._storage.list_resources()
        for item in resources:
            item["octal"] = permissions_to_octal(item["permissions"])
        return resources

    # ==================================================================
    # SIMULATED SYSTEM CALLS: AUDIT LOGS & AI INTEGRATION (Joe & Ahmed)
    # ==================================================================
    def sys_get_security_logs(
        self, admin_session: str, limit: int = 50, event_type: str | None = None
    ) -> list[dict[str, Any]]:
        """Retrieve recent security audit logs. Admin only."""
        self.sys_require_role(admin_session, "admin")
        return self._storage.get_logs(limit=limit, event_type=event_type)

    def sys_flag_suspicious_session(
        self,
        session_id: str | None,
        reason: str,
        *,
        username: str | None = None,
        lock_user: bool = True,
        revoke_session: bool | None = None,
        risk_score: float = 1.0,
    ) -> bool:
        """Hook called by Ahmed's AI module (or built-in AI monitor) on anomaly detection.

        Optionally revokes the suspicious session(s), optionally applies a temporary
        account lock, and always logs an AI_ANOMALY_ALERT event.
        When `revoke_session` is omitted, it follows `lock_user`.
        """
        should_revoke = lock_user if revoke_session is None else bool(revoke_session)
        with self._lock:
            target_user = username
            revoked = False

            if session_id and session_id in self._sessions:
                sess = self._sessions[session_id]
                target_user = sess.username
                if should_revoke:
                    del self._sessions[session_id]
                    revoked = True

            # Also revoke any other active sessions belonging to the flagged user
            if should_revoke and target_user:
                for sid, sess in list(self._sessions.items()):
                    if sess.username == target_user:
                        del self._sessions[sid]
                        revoked = True

            locked = False
            if lock_user and target_user:
                user_rec = self._storage.get_user(target_user)
                # Avoid locking out the last remaining admin account
                if user_rec is not None and not (
                    user_rec["role"] == "admin" and self._storage.count_admins() <= 1
                ):
                    self._storage.lock_user(target_user, duration_sec=self.lockout_duration_sec)
                    locked = True

            self._emit_event(
                event_type="AI_ANOMALY_ALERT",
                username=target_user,
                session_id=session_id,
                action="ai_mitigation",
                success=False,
                details=f"AI flagged suspicious activity: {reason} (revoked={revoked}, locked={locked})",
                risk_score=risk_score,
            )
            return revoked or locked
