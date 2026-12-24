"""Thread-safe SQLite storage backend for users, resources, and security audit logs."""

from __future__ import annotations

import sqlite3
import threading
import time
from typing import Any


class SecurityStorage:
    """Persistent SQLite storage for the OS Security Service.

    Accepts an external lock (e.g., from Ahmed's Process Synchronization module)
    or defaults to Python's threading.RLock for thread safety across OS threads.
    """

    def __init__(self, db_path: str = "security.db", lock: Any | None = None) -> None:
        self.db_path = db_path
        self._lock = lock if lock is not None else threading.RLock()
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        if self.db_path != ":memory:":
            with self._lock:
                self._conn.execute("PRAGMA journal_mode=WAL;")
                self._conn.execute("PRAGMA synchronous=NORMAL;")
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            cur = self._conn.cursor()
            cur.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    username TEXT PRIMARY KEY,
                    password_hash TEXT NOT NULL,
                    role TEXT NOT NULL DEFAULT 'user',
                    is_locked INTEGER NOT NULL DEFAULT 0,
                    locked_until REAL,
                    failed_attempts INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL,
                    last_login REAL
                );

                CREATE TABLE IF NOT EXISTS resources (
                    resource_path TEXT PRIMARY KEY,
                    owner TEXT NOT NULL,
                    permissions TEXT NOT NULL,
                    resource_type TEXT NOT NULL DEFAULT 'file',
                    created_at REAL NOT NULL
                );

                CREATE TABLE IF NOT EXISTS security_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp REAL NOT NULL,
                    event_type TEXT NOT NULL,
                    username TEXT,
                    session_id TEXT,
                    resource TEXT,
                    action TEXT,
                    success INTEGER NOT NULL,
                    details TEXT,
                    risk_score REAL DEFAULT 0.0
                );

                CREATE INDEX IF NOT EXISTS idx_logs_timestamp ON security_logs(timestamp DESC);
                CREATE INDEX IF NOT EXISTS idx_logs_username ON security_logs(username);
                """
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ------------------------------------------------------------------
    # Users CRUD
    # ------------------------------------------------------------------
    def create_user(self, username: str, password_hash: str, role: str) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO users (username, password_hash, role, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (username, password_hash, role, time.time()),
            )
            self._conn.commit()

    def get_user(self, username: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM users WHERE username = ?", (username,)
            ).fetchone()
            return dict(row) if row else None

    def get_all_users_full(self) -> list[dict[str, Any]]:
        """Return every column for all users to warm the in-memory cache on boot."""
        with self._lock:
            rows = self._conn.execute("SELECT * FROM users").fetchall()
            return [dict(r) for r in rows]

    def list_users(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT username, role, is_locked, locked_until, failed_attempts, created_at, last_login
                FROM users
                ORDER BY username ASC
                """
            ).fetchall()
            return [dict(r) for r in rows]

    def count_admins(self) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS cnt FROM users WHERE role = 'admin'"
            ).fetchone()
            return int(row["cnt"]) if row else 0

    def delete_user(self, username: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM users WHERE username = ?", (username,))
            self._conn.commit()
            return cur.rowcount > 0

    def update_password_hash(self, username: str, new_hash: str) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "UPDATE users SET password_hash = ? WHERE username = ?",
                (new_hash, username),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def update_user_role(self, username: str, new_role: str) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "UPDATE users SET role = ? WHERE username = ?",
                (new_role, username),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def record_login_success(self, username: str) -> None:
        with self._lock:
            self._conn.execute(
                """
                UPDATE users
                SET failed_attempts = 0, is_locked = 0, locked_until = NULL, last_login = ?
                WHERE username = ?
                """,
                (time.time(), username),
            )
            self._conn.commit()

    def record_login_failure(
        self, username: str, max_attempts: int, lockout_seconds: float
    ) -> tuple[int, bool]:
        """Increment failed login attempts and lock if threshold is reached."""
        with self._lock:
            row = self._conn.execute(
                "SELECT failed_attempts FROM users WHERE username = ?", (username,)
            ).fetchone()
            if not row:
                return 0, False
            attempts = int(row["failed_attempts"]) + 1
            now_locked = attempts >= max_attempts
            locked_until = (time.time() + lockout_seconds) if now_locked else None
            self._conn.execute(
                """
                UPDATE users
                SET failed_attempts = ?, is_locked = ?, locked_until = ?
                WHERE username = ?
                """,
                (attempts, 1 if now_locked else 0, locked_until, username),
            )
            self._conn.commit()
            return attempts, now_locked

    def lock_user(self, username: str, duration_sec: float | None = None) -> bool:
        locked_until = (time.time() + duration_sec) if duration_sec is not None else None
        with self._lock:
            cur = self._conn.execute(
                "UPDATE users SET is_locked = 1, locked_until = ? WHERE username = ?",
                (locked_until, username),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def unlock_user(self, username: str) -> bool:
        with self._lock:
            cur = self._conn.execute(
                """
                UPDATE users
                SET is_locked = 0, locked_until = NULL, failed_attempts = 0
                WHERE username = ?
                """,
                (username,),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def unlock_expired_accounts(self, now: float) -> list[str]:
        """Unlock all accounts whose temporary lockout timestamp has elapsed."""
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT username FROM users
                WHERE is_locked = 1 AND locked_until IS NOT NULL AND locked_until <= ?
                """,
                (now,),
            ).fetchall()
            unlocked = [r["username"] for r in rows]
            if unlocked:
                self._conn.execute(
                    """
                    UPDATE users
                    SET is_locked = 0, locked_until = NULL, failed_attempts = 0
                    WHERE is_locked = 1 AND locked_until IS NOT NULL AND locked_until <= ?
                    """,
                    (now,),
                )
                self._conn.commit()
            return unlocked

    # ------------------------------------------------------------------
    # Resources & Permissions CRUD
    # ------------------------------------------------------------------
    def upsert_resource(
        self, resource_path: str, owner: str, permissions: str, resource_type: str = "file"
    ) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO resources (resource_path, owner, permissions, resource_type, created_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(resource_path) DO UPDATE SET
                    owner = excluded.owner,
                    permissions = excluded.permissions,
                    resource_type = excluded.resource_type
                """,
                (resource_path, owner, permissions, resource_type, time.time()),
            )
            self._conn.commit()

    def get_resource(self, resource_path: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM resources WHERE resource_path = ?", (resource_path,)
            ).fetchone()
            return dict(row) if row else None

    def list_resources(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM resources ORDER BY resource_path ASC"
            ).fetchall()
            return [dict(r) for r in rows]

    def update_resource_permissions(self, resource_path: str, permissions: str) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "UPDATE resources SET permissions = ? WHERE resource_path = ?",
                (permissions, resource_path),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def update_resource_owner(self, resource_path: str, new_owner: str) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "UPDATE resources SET owner = ? WHERE resource_path = ?",
                (new_owner, resource_path),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def rename_resource(self, old_path: str, new_path: str) -> bool:
        with self._lock:
            # Rename exact resource and any child entries if it was a directory
            cur = self._conn.execute(
                "UPDATE resources SET resource_path = ? WHERE resource_path = ?",
                (new_path, old_path),
            )
            prefix = old_path.rstrip("/") + "/"
            children = self._conn.execute(
                "SELECT resource_path FROM resources WHERE resource_path LIKE ?",
                (prefix + "%",),
            ).fetchall()
            for child in children:
                child_old = child["resource_path"]
                child_new = new_path.rstrip("/") + child_old[len(old_path.rstrip("/")) :]
                self._conn.execute(
                    "UPDATE resources SET resource_path = ? WHERE resource_path = ?",
                    (child_new, child_old),
                )
            self._conn.commit()
            return cur.rowcount > 0 or len(children) > 0

    def remove_resource(self, resource_path: str) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM resources WHERE resource_path = ? OR resource_path LIKE ?",
                (resource_path, resource_path.rstrip("/") + "/%"),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def delete_ephemeral_process_resources(self) -> int:
        """Remove any leftover 'process:*' entries from older runs on boot."""
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM resources WHERE resource_path LIKE 'process:%'"
            )
            self._conn.commit()
            return cur.rowcount

    # ------------------------------------------------------------------
    # Audit Logs
    # ------------------------------------------------------------------
    def get_max_log_id(self) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT COALESCE(MAX(id), 0) AS max_id FROM security_logs"
            ).fetchone()
            return int(row["max_id"]) if row else 0

    def add_logs_batch(self, events: list[dict[str, Any]]) -> None:
        """Insert multiple audit log events in a single SQLite transaction."""
        if not events:
            return
        rows = [
            (
                event.get("id"),
                event["timestamp"],
                event["event_type"],
                event.get("username"),
                event.get("session_id"),
                event.get("resource"),
                event.get("action"),
                1 if event.get("success", True) else 0,
                event.get("details", ""),
                float(event.get("risk_score", 0.0)),
            )
            for event in events
        ]
        with self._lock:
            self._conn.executemany(
                """
                INSERT OR REPLACE INTO security_logs (
                    id, timestamp, event_type, username, session_id,
                    resource, action, success, details, risk_score
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )
            self._conn.commit()

    def add_log(self, event: dict[str, Any]) -> int:
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO security_logs (
                    timestamp, event_type, username, session_id,
                    resource, action, success, details, risk_score
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event["timestamp"],
                    event["event_type"],
                    event.get("username"),
                    event.get("session_id"),
                    event.get("resource"),
                    event.get("action"),
                    1 if event.get("success", True) else 0,
                    event.get("details", ""),
                    float(event.get("risk_score", 0.0)),
                ),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def get_logs(self, limit: int = 50, event_type: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if event_type:
                rows = self._conn.execute(
                    """
                    SELECT * FROM security_logs
                    WHERE event_type = ?
                    ORDER BY id DESC
                    LIMIT ?
                    """,
                    (event_type, limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM security_logs ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            result = []
            for r in rows:
                item = dict(r)
                item["success"] = bool(item["success"])
                result.append(item)
            return result
