"""Core OS Security Service (Service #12 — Afifi).

Provides simulated OS kernel system calls for:
- User authentication & session management (in-memory hot path, < 1 ms)
- Secure salted password storage (bcrypt / scrypt fallback)
- Role-Based Access Control (RBAC) & Unix-style resource permissions
- Ephemeral in-memory 'process:*' resources (never written to SQLite)
- Multithreaded session/lockout monitoring & batched background SQLite audit logging
- Lock-free event subscriber dispatch for GUI/CLI (Joe) & AI (Ahmed)
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from collections import deque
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

MAX_USERNAME_LENGTH = 64
MAX_PASSWORD_LENGTH = 72
EPHEMERAL_PREFIX = "process:"


def _is_ephemeral_resource(norm_res: str) -> bool:
    return norm_res.startswith(EPHEMERAL_PREFIX)


def _validate_username_input(username: str, *, allow_login_chars: bool = False) -> str:
    if not isinstance(username, str) or not username.strip():
        raise ValueError("Please enter a username.")
    if "\x00" in username:
        raise ValueError("Usernames cannot contain null characters.")
    clean = username.strip()
    if len(clean) > MAX_USERNAME_LENGTH:
        raise ValueError(f"Username is too long (maximum {MAX_USERNAME_LENGTH} characters).")
    if not allow_login_chars and ("/" in clean or "\\" in clean or " " in clean):
        raise ValueError("Username cannot contain spaces or slashes.")
    return clean


def _validate_password_input(password: str, *, field_name: str = "Password") -> str:
    if not isinstance(password, str) or not password:
        raise ValueError(f"{field_name} cannot be empty.")
    if "\x00" in password:
        raise ValueError(f"{field_name} cannot contain null characters.")
    if len(password.encode("utf-8")) > MAX_PASSWORD_LENGTH:
        raise ValueError(f"{field_name} is too long (maximum {MAX_PASSWORD_LENGTH} characters).")
    return password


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
        self._users_cache: dict[str, dict[str, Any]] = {}
        self._resources_cache: dict[str, dict[str, Any]] = {}
        self._ephemeral_resources: dict[str, dict[str, Any]] = {}
        self._recent_logs: deque[dict[str, Any]] = deque(maxlen=2000)
        self._next_log_id: int = 1

        self._event_queue: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=5000)
        self._log_write_queue: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=10000)
        self._subscribers: list[Callable[[dict[str, Any]], None]] = []

        self.session_timeout_sec = float(session_timeout_sec)
        self.max_failed_attempts = int(max_failed_attempts)
        self.lockout_duration_sec = float(lockout_duration_sec)
        self.monitor_interval_sec = float(monitor_interval_sec)
        self.bcrypt_rounds = int(bcrypt_rounds)
        self.enforce_password_strength = bool(enforce_password_strength)
        self._ai_auto_revoke = ai_auto_lock if ai_auto_revoke is None else bool(ai_auto_revoke)

        self._stop_event = threading.Event()
        self._log_stop_event = threading.Event()
        self._log_flush_event = threading.Event()
        self._monitor_thread: threading.Thread | None = None
        self._log_writer_thread: threading.Thread | None = None
        self._ai_monitor: Any | None = None
        self._flagged_users: dict[str, dict[str, Any]] = {}

        self._seed_defaults(default_admin_user, default_admin_password)
        self._load_caches()
        self._start_log_writer()

        if start_monitor:
            self._start_background_monitor()

        if enable_ai_monitor:
            self.start_ai_monitor(auto_lock=ai_auto_lock, auto_revoke=self._ai_auto_revoke)

    # ------------------------------------------------------------------
    # Lifecycle, Caches & Background Threads
    # ------------------------------------------------------------------
    def __enter__(self) -> SecurityService:
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.shutdown()

    def _seed_defaults(self, admin_user: str, admin_password: str) -> None:
        """Ensure a root admin account and core OS directories exist on first boot."""
        pending_events: list[dict[str, Any]] = []
        with self._lock:
            self._next_log_id = self._storage.get_max_log_id() + 1
            if self._storage.count_admins() == 0:
                pw_hash = hash_password(admin_password, rounds=self.bcrypt_rounds)
                self._storage.create_user(admin_user, pw_hash, "admin")
                pending_events.append(
                    self._record_event(
                        event_type="SYSTEM_INIT",
                        username=admin_user,
                        details=f"Seeded default admin account '{admin_user}'.",
                        success=True,
                    )
                )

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

            # Remove any stale ephemeral process entries from older DB runs
            self._storage.delete_ephemeral_process_resources()
        self._notify_subscribers(pending_events)

    def _load_caches(self) -> None:
        """Preload persistent users, resources, and recent audit logs into memory."""
        with self._lock:
            self._users_cache = {
                row["username"]: dict(row)
                for row in self._storage.get_all_users_full()
            }
            self._resources_cache = {
                row["resource_path"]: dict(row)
                for row in self._storage.list_resources()
                if not _is_ephemeral_resource(row["resource_path"])
            }
            existing_logs = self._storage.get_logs(limit=1000)
            # get_logs returns newest-first; store oldest-first in deque
            for entry in reversed(existing_logs):
                self._recent_logs.append(entry)
            max_existing = max((int(e["id"]) for e in existing_logs if e.get("id")), default=0)
            if self._next_log_id <= max_existing:
                self._next_log_id = max_existing + 1

    def _count_admins_cached(self) -> int:
        return sum(1 for u in self._users_cache.values() if u.get("role") == "admin")

    def _get_resource(self, norm_res: str) -> dict[str, Any] | None:
        if _is_ephemeral_resource(norm_res):
            return self._ephemeral_resources.get(norm_res)
        return self._resources_cache.get(norm_res)

    def _start_log_writer(self) -> None:
        self._log_writer_thread = threading.Thread(
            target=self._log_writer_loop,
            name="SecurityLogWriterThread",
            daemon=True,
        )
        self._log_writer_thread.start()

    def _drain_log_batch(self, max_items: int = 100) -> list[dict[str, Any]]:
        batch: list[dict[str, Any]] = []
        for _ in range(max_items):
            try:
                batch.append(self._log_write_queue.get_nowait())
            except queue.Empty:
                break
        return batch

    def _log_writer_loop(self) -> None:
        """Background thread: flushes queued audit log events to SQLite in batches."""
        while not self._log_stop_event.is_set():
            self._log_flush_event.wait(timeout=0.25)
            self._log_flush_event.clear()
            batch = self._drain_log_batch(max_items=200)
            if batch:
                try:
                    self._storage.add_logs_batch(batch)
                except Exception as exc:  # pragma: no cover - defensive daemon guard
                    logger.exception("SecurityLogWriterThread error: %s", exc)
        # Final drain before exit
        while True:
            batch = self._drain_log_batch(max_items=500)
            if not batch:
                break
            try:
                self._storage.add_logs_batch(batch)
            except Exception as exc:  # pragma: no cover
                logger.exception("SecurityLogWriterThread shutdown flush error: %s", exc)

    def flush_logs(self, timeout: float = 2.0) -> None:
        """Flush all queued audit logs to SQLite synchronously (bounded wait)."""
        deadline = time.time() + timeout
        self._log_flush_event.set()
        while not self._log_write_queue.empty() and time.time() < deadline:
            time.sleep(0.01)
            self._log_flush_event.set()
        # Drain any remainder directly if thread hasn't caught up yet
        remainder = self._drain_log_batch(max_items=5000)
        if remainder:
            try:
                self._storage.add_logs_batch(remainder)
            except Exception as exc:  # pragma: no cover
                logger.exception("flush_logs direct write error: %s", exc)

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
        pending_events: list[dict[str, Any]] = []

        with self._lock:
            for sid, sess in list(self._sessions.items()):
                if (now - sess.last_activity) >= self.session_timeout_sec:
                    del self._sessions[sid]
                    expired_sessions.append(sid)
                    pending_events.append(
                        self._record_event(
                            event_type="SESSION_EXPIRED",
                            username=sess.username,
                            session_id=sid,
                            details="Session expired due to inactivity.",
                            success=True,
                        )
                    )

            unlocked_users = self._storage.unlock_expired_accounts(now)
            for uname in unlocked_users:
                if uname in self._users_cache:
                    self._users_cache[uname]["is_locked"] = 0
                    self._users_cache[uname]["locked_until"] = None
                    self._users_cache[uname]["failed_attempts"] = 0
                pending_events.append(
                    self._record_event(
                        event_type="ACCOUNT_AUTO_UNLOCKED",
                        username=uname,
                        details="Temporary lockout period elapsed.",
                        success=True,
                    )
                )

        self._notify_subscribers(pending_events)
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
            monitor = self._ai_monitor
            self._ai_monitor = None
        if monitor is not None:
            monitor.stop()

    def shutdown(self) -> None:
        """Stop background threads, flush logs, and close storage cleanly."""
        self.stop_ai_monitor()
        self._stop_event.set()
        if self._monitor_thread is not None and self._monitor_thread.is_alive():
            self._monitor_thread.join(timeout=2.0)
        self._log_stop_event.set()
        self._log_flush_event.set()
        if self._log_writer_thread is not None and self._log_writer_thread.is_alive():
            self._log_writer_thread.join(timeout=2.0)
        self.flush_logs(timeout=1.0)
        self._storage.close()

    # ------------------------------------------------------------------
    # Event Streaming & Audit Logging (Lock-Free Dispatch)
    # ------------------------------------------------------------------
    def get_event_queue(self) -> queue.Queue[dict[str, Any]]:
        """Return thread-safe real-time queue of security events (for Ahmed's AI)."""
        return self._event_queue

    def subscribe_events(self, callback: Callable[[dict[str, Any]], None]) -> None:
        """Register a listener callback notified on every security event."""
        with self._lock:
            self._subscribers.append(callback)

    def _record_event(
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
        """Record an event in memory and enqueue async SQLite & AI delivery.

        Caller MUST hold `self._lock`. Never invokes external callbacks.
        """
        event_id = self._next_log_id
        self._next_log_id += 1
        event = {
            "id": event_id,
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
        self._recent_logs.append(event)

        # Non-blocking push to batched SQLite writer queue
        try:
            self._log_write_queue.put_nowait(dict(event))
        except queue.Full:
            pass

        # Non-blocking push to real-time AI queue (drop oldest if full)
        try:
            self._event_queue.put_nowait(dict(event))
        except queue.Full:
            try:
                self._event_queue.get_nowait()
                self._event_queue.put_nowait(dict(event))
            except queue.Empty:
                pass

        return event

    def _notify_subscribers(self, events: dict[str, Any] | list[dict[str, Any]]) -> None:
        """Deliver recorded events to subscribers AFTER releasing `self._lock`."""
        if not events:
            return
        event_list = [events] if isinstance(events, dict) else events
        with self._lock:
            callbacks = list(self._subscribers)
        if not callbacks:
            return
        for event in event_list:
            for cb in callbacks:
                try:
                    cb(dict(event))
                except Exception as exc:
                    logger.warning("Security event subscriber raised error: %s", exc)

    # ------------------------------------------------------------------
    # Internal Session Validation (Pure In-Memory)
    # ------------------------------------------------------------------
    def _validate_session(self, session_id: str, *, touch: bool = True) -> Session:
        if not session_id or not isinstance(session_id, str):
            raise AuthenticationError("Please sign in first.")

        expired_event: dict[str, Any] | None = None
        sess_snapshot: Session | None = None
        locked_user: str | None = None

        with self._lock:
            sess = self._sessions.get(session_id)
            if sess is None:
                raise AuthenticationError("Your session has ended. Please sign in again.")

            now = time.time()
            if (now - sess.last_activity) >= self.session_timeout_sec:
                del self._sessions[session_id]
                expired_event = self._record_event(
                    event_type="SESSION_EXPIRED",
                    username=sess.username,
                    session_id=session_id,
                    details="Session timed out due to inactivity.",
                    success=False,
                )
            else:
                user = self._users_cache.get(sess.username)
                if user is None or user["is_locked"]:
                    del self._sessions[session_id]
                    locked_user = sess.username
                else:
                    # Keep role synced in case admin updated it mid-session
                    sess.role = user["role"]
                    if touch:
                        sess.last_activity = now
                    sess_snapshot = Session(
                        session_id=sess.session_id,
                        username=sess.username,
                        role=sess.role,
                        login_time=sess.login_time,
                        last_activity=sess.last_activity,
                    )

        if expired_event is not None:
            self._notify_subscribers(expired_event)
            raise AuthenticationError("Your session timed out due to inactivity. Please sign in again.")
        if locked_user is not None:
            raise AccountLockedError(f"Account '{locked_user}' is locked or unavailable.")
        assert sess_snapshot is not None
        return sess_snapshot

    def peek_session(self, session_id: str) -> dict[str, Any]:
        """Validate session without refreshing idle timer (for live dashboard polling)."""
        return self._validate_session(session_id, touch=False).to_dict()

    def _validate_password_policy(self, password: str) -> PasswordAssessment:
        _validate_password_input(password)
        assessment = assess_password_strength(password)
        if self.enforce_password_strength and assessment.rating == "weak":
            reasons = " ".join(assessment.feedback)
            raise WeakPasswordError(
                f"Password is too weak (score {assessment.score}/100). {reasons}"
            )
        return assessment

    # ==================================================================
    # SIMULATED SYSTEM CALLS: AUTHENTICATION & USER MANAGEMENT (Joe)
    # ==================================================================
    def sys_assess_password(self, password: str) -> dict[str, Any]:
        """Helper syscall so Joe's GUI/CLI can show real-time password strength."""
        if not isinstance(password, str) or len(password.encode("utf-8")) > MAX_PASSWORD_LENGTH:
            raise ValueError(f"Password must be text of at most {MAX_PASSWORD_LENGTH} characters.")
        res = assess_password_strength(password)
        return {
            "score": res.score,
            "rating": res.rating,
            "entropy_bits": res.entropy_bits,
            "feedback": res.feedback,
        }

    def ensure_demo_target_user(
        self, username: str = "sara", password: str = "Sara#Target26"
    ) -> None:
        """Create/reset a dedicated non-admin test account for the Password attack button."""
        clean_user = _validate_username_input(username)
        with self._lock:
            existing = self._users_cache.get(clean_user)
            if existing is not None and existing["role"] == "admin":
                raise PermissionDeniedError(
                    f"Refusing to run a password attack on admin account '{clean_user}'."
                )
            if existing is None:
                pw_hash = hash_password(password, rounds=4)
                self._storage.create_user(clean_user, pw_hash, "user")
                self._storage.upsert_resource(f"/home/{clean_user}", clean_user, "rwx------", "dir")
                self._users_cache[clean_user] = self._storage.get_user(clean_user) or {
                    "username": clean_user,
                    "password_hash": pw_hash,
                    "role": "user",
                    "is_locked": 0,
                    "locked_until": None,
                    "failed_attempts": 0,
                    "created_at": time.time(),
                    "last_login": None,
                }
                self._resources_cache[f"/home/{clean_user}"] = {
                    "resource_path": f"/home/{clean_user}",
                    "owner": clean_user,
                    "permissions": "rwx------",
                    "resource_type": "dir",
                    "created_at": time.time(),
                }
            else:
                self._storage.unlock_user(clean_user)
                existing["is_locked"] = 0
                existing["locked_until"] = None
                existing["failed_attempts"] = 0
                self._flagged_users.pop(clean_user, None)

    def sys_login(self, username: str, password: str) -> dict[str, Any]:
        """Authenticate a user and return a new active session dict."""
        if not isinstance(username, str) or not username.strip() or not isinstance(password, str) or not password:
            raise AuthenticationError("Please enter both a username and a password.")
        if "\x00" in username or "\x00" in password:
            raise AuthenticationError("Username and password cannot contain null characters.")
        clean_user = username.strip()
        if len(clean_user) > MAX_USERNAME_LENGTH or len(password.encode("utf-8")) > MAX_PASSWORD_LENGTH:
            raise AuthenticationError("Invalid username or password.")

        event: dict[str, Any] | None = None
        result: dict[str, Any] | None = None
        error_to_raise: Exception | None = None

        with self._lock:
            user = self._users_cache.get(clean_user)
            if user is None:
                event = self._record_event(
                    event_type="LOGIN_FAILED",
                    username=clean_user,
                    action="login",
                    success=False,
                    details="Unknown username.",
                )
                error_to_raise = AuthenticationError("Invalid username or password.")
            else:
                now = time.time()
                if user["is_locked"]:
                    if user["locked_until"] is not None and now >= user["locked_until"]:
                        self._storage.unlock_user(clean_user)
                        user["is_locked"] = 0
                        user["locked_until"] = None
                        user["failed_attempts"] = 0
                    else:
                        remaining = (
                            max(1, int(user["locked_until"] - now))
                            if user["locked_until"] is not None
                            else None
                        )
                        msg = (
                            f"Account '{clean_user}' is temporarily locked; try again in {remaining} seconds."
                            if remaining is not None
                            else f"Account '{clean_user}' is locked; ask an administrator to unlock it."
                        )
                        event = self._record_event(
                            event_type="LOGIN_BLOCKED_LOCKED",
                            username=clean_user,
                            action="login",
                            success=False,
                            details=msg,
                        )
                        error_to_raise = AccountLockedError(msg)

                if error_to_raise is None:
                    if not verify_password(password, user["password_hash"]):
                        attempts, now_locked = self._storage.record_login_failure(
                            clean_user, self.max_failed_attempts, self.lockout_duration_sec
                        )
                        user["failed_attempts"] = attempts
                        if now_locked:
                            user["is_locked"] = 1
                            user["locked_until"] = time.time() + self.lockout_duration_sec
                            details = (
                                f"{attempts} wrong passwords for user {clean_user}: "
                                f"account locked for {int(self.lockout_duration_sec)} seconds."
                            )
                        else:
                            details = (
                                f"Invalid password (attempt {attempts}/{self.max_failed_attempts})."
                            )
                        event = self._record_event(
                            event_type="ACCOUNT_LOCKED" if now_locked else "LOGIN_FAILED",
                            username=clean_user,
                            action="login",
                            success=False,
                            details=details,
                        )
                        if now_locked:
                            error_to_raise = AccountLockedError(
                                f"Too many wrong passwords; account '{clean_user}' is locked "
                                f"for {int(self.lockout_duration_sec)} seconds."
                            )
                        else:
                            error_to_raise = AuthenticationError("Invalid username or password.")
                    else:
                        self._storage.record_login_success(clean_user)
                        user["failed_attempts"] = 0
                        user["is_locked"] = 0
                        user["locked_until"] = None
                        user["last_login"] = now
                        sid = generate_session_token(24)
                        sess = Session(
                            session_id=sid,
                            username=clean_user,
                            role=user["role"],
                            login_time=now,
                            last_activity=now,
                        )
                        self._sessions[sid] = sess
                        event = self._record_event(
                            event_type="LOGIN_SUCCESS",
                            username=clean_user,
                            session_id=sid,
                            action="login",
                            success=True,
                            details=f"Signed in with role '{user['role']}'.",
                        )
                        result = sess.to_dict()

        if event is not None:
            self._notify_subscribers(event)
        if error_to_raise is not None:
            raise error_to_raise
        assert result is not None
        return result

    def sys_logout(self, session_id: str) -> bool:
        """Terminate an active user session."""
        event: dict[str, Any] | None = None
        with self._lock:
            sess = self._sessions.pop(session_id, None)
            if sess is None:
                return False
            event = self._record_event(
                event_type="LOGOUT",
                username=sess.username,
                session_id=session_id,
                action="logout",
                success=True,
                details="User signed out.",
            )
        self._notify_subscribers(event)
        return True

    def sys_get_current_user(self, session_id: str) -> dict[str, Any]:
        """Return metadata for the currently authenticated session (CLI `whoami`)."""
        return self._validate_session(session_id).to_dict()

    def sys_get_current_role(self, session_id: str) -> str:
        """Return the active user's role from memory without hitting SQLite."""
        return self._validate_session(session_id).role

    def sys_list_users(self, admin_session: str) -> list[dict[str, Any]]:
        """Return all user accounts (without password hashes). Admin only."""
        self.sys_require_role(admin_session, "admin")
        with self._lock:
            return [
                {
                    "username": u["username"],
                    "role": u["role"],
                    "is_locked": u["is_locked"],
                    "locked_until": u["locked_until"],
                    "failed_attempts": u["failed_attempts"],
                    "created_at": u["created_at"],
                    "last_login": u["last_login"],
                }
                for u in sorted(self._users_cache.values(), key=lambda x: x["username"])
            ]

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

        clean_user = _validate_username_input(username)
        clean_role = role.strip().lower() if isinstance(role, str) else ""
        if clean_role not in VALID_ROLES:
            raise ValueError(f"Choose one of these roles: {', '.join(VALID_ROLES)}.")

        self._validate_password_policy(password)

        event: dict[str, Any]
        with self._lock:
            if clean_user in self._users_cache:
                raise UserAlreadyExistsError(f"User '{clean_user}' already exists.")

            pw_hash = hash_password(password, rounds=self.bcrypt_rounds)
            now = time.time()
            self._storage.create_user(clean_user, pw_hash, clean_role)
            self._users_cache[clean_user] = {
                "username": clean_user,
                "password_hash": pw_hash,
                "role": clean_role,
                "is_locked": 0,
                "locked_until": None,
                "failed_attempts": 0,
                "created_at": now,
                "last_login": None,
            }
            home_path = f"/home/{clean_user}"
            self._storage.upsert_resource(home_path, clean_user, "rwx------", "dir")
            self._resources_cache[home_path] = {
                "resource_path": home_path,
                "owner": clean_user,
                "permissions": "rwx------",
                "resource_type": "dir",
                "created_at": now,
            }
            event = self._record_event(
                event_type="USER_CREATED",
                username=admin.username,
                session_id=admin_session,
                resource=clean_user,
                action="create_user",
                success=True,
                details=f"Created user '{clean_user}' with role '{clean_role}'.",
            )

        self._notify_subscribers(event)
        return True

    def sys_delete_user(self, admin_session: str, username: str) -> bool:
        """Delete a user account and revoke their active sessions. Admin only."""
        admin = self._validate_session(admin_session)
        self.sys_require_role(admin_session, "admin")

        clean_user = _validate_username_input(username, allow_login_chars=True)
        event: dict[str, Any]
        with self._lock:
            target = self._users_cache.get(clean_user)
            if target is None:
                raise UserNotFoundError(f"User '{clean_user}' does not exist.")
            if target["role"] == "admin" and self._count_admins_cached() <= 1:
                raise PermissionDeniedError("You cannot delete the last remaining admin account.")

            for sid, sess in list(self._sessions.items()):
                if sess.username == clean_user:
                    del self._sessions[sid]

            self._storage.delete_user(clean_user)
            self._users_cache.pop(clean_user, None)
            self._flagged_users.pop(clean_user, None)
            event = self._record_event(
                event_type="USER_DELETED",
                username=admin.username,
                session_id=admin_session,
                resource=clean_user,
                action="delete_user",
                success=True,
                details=f"Deleted user '{clean_user}'.",
            )

        self._notify_subscribers(event)
        return True

    def sys_change_role(self, admin_session: str, username: str, new_role: str) -> bool:
        """Change a user's RBAC role. Admin only."""
        admin = self._validate_session(admin_session)
        self.sys_require_role(admin_session, "admin")

        clean_user = _validate_username_input(username, allow_login_chars=True)
        clean_role = new_role.strip().lower() if isinstance(new_role, str) else ""
        if clean_role not in VALID_ROLES:
            raise ValueError(f"Choose one of these roles: {', '.join(VALID_ROLES)}.")

        event: dict[str, Any]
        with self._lock:
            target = self._users_cache.get(clean_user)
            if target is None:
                raise UserNotFoundError(f"User '{clean_user}' does not exist.")
            if target["role"] == "admin" and clean_role != "admin" and self._count_admins_cached() <= 1:
                raise PermissionDeniedError("You cannot remove admin access from the last remaining admin.")

            old_role = target["role"]
            self._storage.update_user_role(clean_user, clean_role)
            target["role"] = clean_role
            event = self._record_event(
                event_type="ROLE_CHANGED",
                username=admin.username,
                session_id=admin_session,
                resource=clean_user,
                action="change_role",
                success=True,
                details=f"Changed role of '{clean_user}' from '{old_role}' to '{clean_role}'.",
            )

        self._notify_subscribers(event)
        return True

    def sys_unlock_user(self, admin_session: str, username: str) -> bool:
        """Manually unlock a locked user account. Admin only."""
        admin = self._validate_session(admin_session)
        self.sys_require_role(admin_session, "admin")

        clean_user = _validate_username_input(username, allow_login_chars=True)
        event: dict[str, Any]
        with self._lock:
            user = self._users_cache.get(clean_user)
            if user is None:
                raise UserNotFoundError(f"User '{clean_user}' does not exist.")
            self._storage.unlock_user(clean_user)
            user["is_locked"] = 0
            user["locked_until"] = None
            user["failed_attempts"] = 0
            self._flagged_users.pop(clean_user, None)
            event = self._record_event(
                event_type="ACCOUNT_UNLOCKED",
                username=admin.username,
                session_id=admin_session,
                resource=clean_user,
                action="unlock_user",
                success=True,
                details=f"Unlocked account '{clean_user}'.",
            )

        self._notify_subscribers(event)
        return True

    def sys_change_password(
        self, session_id: str, old_password: str, new_password: str
    ) -> bool:
        """Allow an authenticated user to change their own password."""
        sess = self._validate_session(session_id)
        _validate_password_input(old_password, field_name="Current password")
        self._validate_password_policy(new_password)

        event: dict[str, Any]
        failed = False
        with self._lock:
            user = self._users_cache.get(sess.username)
            if user is None or not verify_password(old_password, user["password_hash"]):
                event = self._record_event(
                    event_type="PASSWORD_CHANGE_FAILED",
                    username=sess.username,
                    session_id=session_id,
                    action="change_password",
                    success=False,
                    details="Current password was incorrect.",
                )
                failed = True
            else:
                new_hash = hash_password(new_password, rounds=self.bcrypt_rounds)
                self._storage.update_password_hash(sess.username, new_hash)
                user["password_hash"] = new_hash
                event = self._record_event(
                    event_type="PASSWORD_CHANGED",
                    username=sess.username,
                    session_id=session_id,
                    action="change_password",
                    success=True,
                    details="Password updated successfully.",
                )

        self._notify_subscribers(event)
        if failed:
            raise AuthenticationError("Current password is incorrect.")
        return True

    # ==================================================================
    # SIMULATED SYSTEM CALLS: ACCESS CONTROL (Aya, Layan, Habiba, Youmna)
    # ==================================================================
    def sys_require_role(self, session_id: str, required_role: str) -> bool:
        """1-line RBAC guard for admin/user-only operations (Habiba, Layan, Youmna)."""
        sess = self._validate_session(session_id)
        req = required_role.strip().lower() if isinstance(required_role, str) else ""
        if not role_satisfies(sess.role, req):
            with self._lock:
                event = self._record_event(
                    event_type="PERMISSION_DENIED",
                    username=sess.username,
                    session_id=session_id,
                    resource=f"role:{req}",
                    action="require_role",
                    success=False,
                    details=f"Role '{sess.role}' cannot perform '{req}'-only operation.",
                )
            self._notify_subscribers(event)
            raise PermissionDeniedError(
                f"Access Denied: This action requires '{req}' privileges (your role is '{sess.role}')."
            )
        return True

    def sys_check_permission(self, session_id: str, resource: str, action: str) -> bool:
        """Primary access control syscall (pure in-memory, < 1 ms).

        Returns True if permitted; logs and raises PermissionDeniedError if denied.
        """
        sess = self._validate_session(session_id)
        norm_res = normalize_resource_path(resource)
        if not isinstance(action, str) or not action.strip():
            raise ValueError("Please specify a valid action.")
        norm_action = action.strip().lower()

        if norm_action not in ACTION_TO_BIT:
            raise ValueError(f"Unknown action '{action}'.")

        allowed = False
        reason = ""
        event: dict[str, Any]

        with self._lock:
            if sess.role == "admin":
                allowed = True
                reason = "Admin privilege granted."
            else:
                res_record = self._get_resource(norm_res)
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
                    elif norm_res.startswith("/"):
                        allowed, reason = self._check_unregistered_path(sess, norm_res, norm_action)
                    else:
                        if norm_action in {"mount", "unmount", "reset", "clear", "delete", "lock", "unlock"}:
                            allowed = False
                            reason = f"'{norm_action}' on device '{norm_res}' requires admin role."
                        elif sess.role == "guest" and ACTION_TO_BIT[norm_action] != "r":
                            allowed = False
                            reason = f"Guest users cannot perform '{norm_action}' on '{norm_res}'."
                        else:
                            allowed = True

            if allowed:
                event = self._record_event(
                    event_type="PERMISSION_GRANTED",
                    username=sess.username,
                    session_id=session_id,
                    resource=norm_res,
                    action=norm_action,
                    success=True,
                    details=reason or "Access granted.",
                )
            else:
                event = self._record_event(
                    event_type="PERMISSION_DENIED",
                    username=sess.username,
                    session_id=session_id,
                    resource=norm_res,
                    action=norm_action,
                    success=False,
                    details=reason,
                )

        self._notify_subscribers(event)
        if not allowed:
            raise PermissionDeniedError(
                f"Access Denied: User '{sess.username}' ({sess.role}) cannot "
                f"'{norm_action}' on '{norm_res}'. {reason}"
            )
        return True

    def _check_unregistered_path(
        self, sess: Session, norm_path: str, norm_action: str
    ) -> tuple[bool, str]:
        """Evaluate access for an unregistered file path using the in-memory cache."""
        cur = parent_path(norm_path)
        while cur is not None:
            parent_rec = self._resources_cache.get(cur)
            if parent_rec is not None:
                is_owner = parent_rec["owner"] == sess.username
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
        """Register ownership and permissions for a file, dir, device, or ephemeral process."""
        sess = self._validate_session(session_id)
        norm_res = normalize_resource_path(resource)
        norm_perm = normalize_permissions(permissions)
        ephemeral = _is_ephemeral_resource(norm_res)
        if ephemeral and resource_type == "file":
            resource_type = "process"

        denied_event: dict[str, Any] | None = None
        denied_msg: str | None = None
        ok_event: dict[str, Any] | None = None

        with self._lock:
            if sess.role != "admin":
                existing = self._get_resource(norm_res)
                if existing is not None and existing["owner"] != sess.username:
                    denied_msg = (
                        f"Access Denied: Resource '{norm_res}' is already owned by '{existing['owner']}'."
                    )
                elif norm_res.startswith("/"):
                    ok, reason = self._check_unregistered_path(sess, norm_res, "create")
                    if not ok:
                        denied_event = self._record_event(
                            event_type="PERMISSION_DENIED",
                            username=sess.username,
                            session_id=session_id,
                            resource=norm_res,
                            action="register_resource",
                            success=False,
                            details=reason,
                        )
                        denied_msg = f"Access Denied: Cannot register '{norm_res}'. {reason}"

            if denied_msg is None:
                record = {
                    "resource_path": norm_res,
                    "owner": sess.username,
                    "permissions": norm_perm,
                    "resource_type": resource_type,
                    "created_at": time.time(),
                }
                if ephemeral:
                    self._ephemeral_resources[norm_res] = record
                else:
                    self._storage.upsert_resource(norm_res, sess.username, norm_perm, resource_type)
                    self._resources_cache[norm_res] = record
                ok_event = self._record_event(
                    event_type="RESOURCE_REGISTERED",
                    username=sess.username,
                    session_id=session_id,
                    resource=norm_res,
                    action="register",
                    success=True,
                    details=f"Owner='{sess.username}', perms='{norm_perm}' ({permissions_to_octal(norm_perm)}).",
                )

        if denied_event is not None:
            self._notify_subscribers(denied_event)
        if denied_msg is not None:
            raise PermissionDeniedError(denied_msg)
        if ok_event is not None:
            self._notify_subscribers(ok_event)
        return True

    def sys_chmod(self, session_id: str, resource: str, permissions: str) -> bool:
        """Change permissions on a resource (owner or admin only)."""
        sess = self._validate_session(session_id)
        norm_res = normalize_resource_path(resource)
        norm_perm = normalize_permissions(permissions)

        denied_event: dict[str, Any] | None = None
        denied_msg: str | None = None
        ok_event: dict[str, Any] | None = None

        with self._lock:
            rec = self._get_resource(norm_res)
            if rec is None:
                raise ResourceNotFoundError(f"Resource '{norm_res}' is not registered.")
            if sess.role != "admin" and rec["owner"] != sess.username:
                denied_event = self._record_event(
                    event_type="PERMISSION_DENIED",
                    username=sess.username,
                    session_id=session_id,
                    resource=norm_res,
                    action="chmod",
                    success=False,
                    details="Only the owner or an admin can change permissions.",
                )
                denied_msg = (
                    f"Access Denied: Only owner '{rec['owner']}' or an admin can change permissions on '{norm_res}'."
                )
            else:
                if not _is_ephemeral_resource(norm_res):
                    self._storage.update_resource_permissions(norm_res, norm_perm)
                rec["permissions"] = norm_perm
                ok_event = self._record_event(
                    event_type="CHMOD",
                    username=sess.username,
                    session_id=session_id,
                    resource=norm_res,
                    action="chmod",
                    success=True,
                    details=f"Permissions updated to '{norm_perm}' ({permissions_to_octal(norm_perm)}).",
                )

        if denied_event is not None:
            self._notify_subscribers(denied_event)
        if denied_msg is not None:
            raise PermissionDeniedError(denied_msg)
        if ok_event is not None:
            self._notify_subscribers(ok_event)
        return True

    def sys_chown(self, admin_session: str, resource: str, new_owner: str) -> bool:
        """Transfer ownership of a resource to another user. Admin only."""
        admin = self._validate_session(admin_session)
        self.sys_require_role(admin_session, "admin")
        norm_res = normalize_resource_path(resource)
        clean_owner = _validate_username_input(new_owner, allow_login_chars=True)

        event: dict[str, Any]
        with self._lock:
            rec = self._get_resource(norm_res)
            if rec is None:
                raise ResourceNotFoundError(f"Resource '{norm_res}' is not registered.")
            if clean_owner not in self._users_cache:
                raise UserNotFoundError(f"User '{clean_owner}' does not exist.")
            if not _is_ephemeral_resource(norm_res):
                self._storage.update_resource_owner(norm_res, clean_owner)
            rec["owner"] = clean_owner
            event = self._record_event(
                event_type="CHOWN",
                username=admin.username,
                session_id=admin_session,
                resource=norm_res,
                action="chown",
                success=True,
                details=f"Owner changed to '{clean_owner}'.",
            )

        self._notify_subscribers(event)
        return True

    def sys_rename_resource(
        self, old_path: str, new_path: str, session_id: str | None = None
    ) -> bool:
        """Sync permission records when File Management renames or moves a resource."""
        if session_id is not None:
            self.sys_check_permission(session_id, old_path, "rename")

        old_norm = normalize_resource_path(old_path)
        new_norm = normalize_resource_path(new_path)
        event: dict[str, Any] | None = None

        with self._lock:
            if _is_ephemeral_resource(old_norm):
                rec = self._ephemeral_resources.pop(old_norm, None)
                renamed = rec is not None
                if rec is not None:
                    rec["resource_path"] = new_norm
                    self._ephemeral_resources[new_norm] = rec
            else:
                renamed = self._storage.rename_resource(old_norm, new_norm)
                old_prefix = old_norm.rstrip("/") + "/"
                moved_keys = [
                    k for k in self._resources_cache
                    if k == old_norm or k.startswith(old_prefix)
                ]
                for key in moved_keys:
                    rec = self._resources_cache.pop(key)
                    new_key = (
                        new_norm
                        if key == old_norm
                        else new_norm.rstrip("/") + key[len(old_norm.rstrip("/")) :]
                    )
                    rec["resource_path"] = new_key
                    self._resources_cache[new_key] = rec
            if renamed:
                event = self._record_event(
                    event_type="RESOURCE_RENAMED",
                    session_id=session_id,
                    resource=new_norm,
                    action="rename",
                    success=True,
                    details=f"Renamed resource metadata from '{old_norm}' to '{new_norm}'.",
                )

        if event is not None:
            self._notify_subscribers(event)
        return renamed

    def sys_remove_resource(self, resource: str, session_id: str | None = None) -> bool:
        """Remove permission metadata when File Management or Scheduler removes a resource."""
        if session_id is not None:
            self.sys_check_permission(session_id, resource, "delete")

        norm_res = normalize_resource_path(resource)
        event: dict[str, Any] | None = None

        with self._lock:
            if _is_ephemeral_resource(norm_res):
                removed = self._ephemeral_resources.pop(norm_res, None) is not None
            else:
                removed = self._storage.remove_resource(norm_res)
                prefix = norm_res.rstrip("/") + "/"
                for key in [k for k in self._resources_cache if k == norm_res or k.startswith(prefix)]:
                    del self._resources_cache[key]
            if removed:
                event = self._record_event(
                    event_type="RESOURCE_REMOVED",
                    session_id=session_id,
                    resource=norm_res,
                    action="delete",
                    success=True,
                    details=f"Removed resource metadata for '{norm_res}'.",
                )

        if event is not None:
            self._notify_subscribers(event)
        return removed

    def sys_list_resources(self, session_id: str) -> list[dict[str, Any]]:
        """List persistent registered resources and their permissions."""
        self._validate_session(session_id)
        with self._lock:
            result = []
            for key in sorted(self._resources_cache):
                item = dict(self._resources_cache[key])
                item["octal"] = permissions_to_octal(item["permissions"])
                result.append(item)
            return result

    # ==================================================================
    # AUDIT LOGS, DASHBOARD SNAPSHOTS & AI HOOKS (Joe & Ahmed)
    # ==================================================================
    def sys_get_security_logs(
        self, admin_session: str, limit: int = 50, event_type: str | None = None
    ) -> list[dict[str, Any]]:
        """Retrieve recent security audit logs (newest first). Admin only."""
        self.sys_require_role(admin_session, "admin")
        safe_limit = max(1, min(int(limit), 5000))
        with self._lock:
            if safe_limit <= len(self._recent_logs) or event_type is not None:
                entries = list(reversed(self._recent_logs))
                if event_type:
                    entries = [e for e in entries if e.get("event_type") == event_type]
                if len(entries) >= safe_limit or len(self._recent_logs) < self._recent_logs.maxlen:
                    return [dict(e) for e in entries[:safe_limit]]
        # Rare fallback for very deep history beyond the in-memory deque
        self.flush_logs(timeout=1.0)
        return self._storage.get_logs(limit=safe_limit, event_type=event_type)

    def get_recent_logs_since(
        self, after_id: int = 0, limit: int = 100
    ) -> list[dict[str, Any]]:
        """Pure in-memory chronological slice of logs newer than `after_id`."""
        with self._lock:
            items = [dict(e) for e in self._recent_logs if int(e.get("id", 0)) > after_id]
        return items[-limit:]

    def get_security_snapshot(self, session_id: str) -> dict[str, Any]:
        """Fast in-memory snapshot for Joe's Security Dashboard panel.

        Does NOT refresh the session's idle timer. Admins see system-wide state;
        regular/guest users see only their own account and events.
        """
        sess = self._validate_session(session_id, touch=False)
        is_admin = sess.role == "admin"
        with self._lock:
            active_sessions = [
                {"username": s.username, "role": s.role, "login_time": s.login_time}
                for s in self._sessions.values()
                if is_admin or s.username == sess.username
            ]
            locked_users = [
                {
                    "username": u["username"],
                    "role": u["role"],
                    "failed_attempts": u["failed_attempts"],
                    "locked_until": u["locked_until"],
                }
                for u in sorted(self._users_cache.values(), key=lambda x: x["username"])
                if u["is_locked"] and (is_admin or u["username"] == sess.username)
            ]
            flagged_users = [
                dict(info)
                for uname, info in sorted(self._flagged_users.items())
                if is_admin or uname == sess.username
            ]
            recent_events = [
                dict(e)
                for e in reversed(self._recent_logs)
                if e.get("event_type") not in {"PERMISSION_GRANTED", "SYSTEM_INIT"}
                and not str(e.get("resource") or "").startswith(EPHEMERAL_PREFIX)
                and (is_admin or e.get("username") == sess.username)
            ][:8]
            ai_alerts = sum(
                1
                for e in self._recent_logs
                if e.get("event_type") == "AI_ANOMALY_ALERT"
                and (is_admin or e.get("username") == sess.username)
            )
            ephemeral_count = len(self._ephemeral_resources)

        return {
            "viewer": sess.username,
            "viewer_role": sess.role,
            "active_sessions": active_sessions,
            "locked_users": locked_users,
            "flagged_users": flagged_users,
            "recent_events": recent_events,
            "ai_alerts": ai_alerts,
            "ephemeral_process_count": ephemeral_count,
        }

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
        event: dict[str, Any]
        with self._lock:
            target_user = username
            revoked = False

            if session_id and session_id in self._sessions:
                sess = self._sessions[session_id]
                target_user = sess.username
                if should_revoke:
                    del self._sessions[session_id]
                    revoked = True

            if should_revoke and target_user:
                for sid, sess in list(self._sessions.items()):
                    if sess.username == target_user:
                        del self._sessions[sid]
                        revoked = True

            locked = False
            if lock_user and target_user:
                user_rec = self._users_cache.get(target_user)
                if user_rec is not None and not (
                    user_rec["role"] == "admin" and self._count_admins_cached() <= 1
                ):
                    self._storage.lock_user(target_user, duration_sec=self.lockout_duration_sec)
                    user_rec["is_locked"] = 1
                    user_rec["locked_until"] = time.time() + self.lockout_duration_sec
                    locked = True

            if target_user:
                self._flagged_users[target_user] = {
                    "username": target_user,
                    "reason": str(reason)[:240],
                    "risk_score": float(risk_score),
                    "timestamp": time.time(),
                    "locked": locked,
                    "revoked": revoked,
                }

            event = self._record_event(
                event_type="AI_ANOMALY_ALERT",
                username=target_user,
                session_id=session_id,
                action="ai_mitigation",
                success=False,
                details=f"AI flagged suspicious activity: {reason} (revoked={revoked}, locked={locked})",
                risk_score=risk_score,
            )

        self._notify_subscribers(event)
        return revoked or locked
