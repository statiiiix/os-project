"""Team OS Security Integration Module (Afifi -> Joe's os_interface & teammates).

Drop-in adapter expected by Joe's `os_interface` package.

How to run from E:\\os\\OS_Interface:
  1. Core security in GUI / CLI (8 built-in commands):
       python -m os_interface gui
       python -m os_interface cli

  2. Full security + AI tools in GUI / CLI (adds users, chrole, unlock,
     mkres, lsres, checkperm, pwcheck, aieval, simattack):
       python -m os_interface gui --services security
       python -m os_interface cli --services security

Default Admin credentials (first boot):
  username: admin
  password: Admin@123
"""

from __future__ import annotations

import atexit
import datetime
import os
import sys
import time
from pathlib import Path
from typing import Any

# Ensure `security_service` package is importable whether placed next to this
# file or in the parent workspace directory (e.g., E:\os\security_service).
_THIS_DIR = Path(__file__).resolve().parent
for _candidate in (str(_THIS_DIR), str(_THIS_DIR.parent)):
    if _candidate not in sys.path:
        sys.path.insert(0, _candidate)

from security_service import (  # noqa: E402
    AccountLockedError,
    AuthenticationError,
    PermissionDeniedError,
    ResourceNotFoundError,
    SecurityAnomalyDetector,
    SecurityError,
    SecurityService,
    UserAlreadyExistsError,
    UserNotFoundError,
    WeakPasswordError,
)


def _fmt_ts(ts: float | None) -> str | None:
    if ts is None:
        return None
    return datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")


# Shared kernel SecurityService singleton (used by Joe's GUI/CLI and all teammates)
_DB_PATH = os.environ.get("OS_SECURITY_DB", str(_THIS_DIR / "os_security.db"))
service = SecurityService(
    db_path=_DB_PATH,
    default_admin_user="admin",
    default_admin_password="Admin@123",
    max_failed_attempts=5,
    lockout_duration_sec=120.0,
    session_timeout_sec=1800.0,
    enable_ai_monitor=True,
    ai_auto_lock=True,
)
atexit.register(service.shutdown)


def _seed_sample_resources() -> None:
    """Seed two sample protected system/shared files on first boot for easy testing."""
    with service._lock:
        if service._storage.get_resource("/system/config.sys") is None:
            service._storage.upsert_resource("/system/config.sys", "admin", "rwxr--r--", "file")
        if service._storage.get_resource("/shared/welcome.txt") is None:
            service._storage.upsert_resource("/shared/welcome.txt", "admin", "rwxrwxr--", "file")


_seed_sample_resources()


# ======================================================================
# 8 CORE SECURITY SYSTEM CALLS EXPECTED BY JOE'S `os_interface/core.py`
# ======================================================================
def sys_login(username: str, password: str) -> str:
    """Authenticate user and return session_id token string for Joe's Console."""
    session = service.sys_login(username, password)
    return session["session_id"]


def sys_logout(session_id: str) -> str:
    """End active session."""
    service.sys_logout(session_id)
    return "Signed out."


def sys_get_current_user(session_id: str) -> dict[str, Any]:
    """Return active user identity and session details (`whoami`)."""
    info = service.sys_get_current_user(session_id)
    return {
        "username": info["username"],
        "role": info["role"],
        "login_time": _fmt_ts(info["login_time"]),
        "last_activity": _fmt_ts(info["last_activity"]),
        "session_id": info["session_id"][:12] + "...",
    }


def sys_create_user(
    session_id: str, username: str, password: str, role: str = "user"
) -> str:
    """Create a new OS user account (`adduser`). Admin only."""
    service.sys_create_user(session_id, username, password, role=role)
    return f"Created user '{username}' with role '{role}' (home: /home/{username})."


def sys_delete_user(session_id: str, username: str) -> str:
    """Delete an existing OS user account (`deluser`). Admin only."""
    service.sys_delete_user(session_id, username)
    return f"Deleted user '{username}' and revoked active sessions."


def sys_change_password(
    session_id: str, old_password: str, new_password: str
) -> str:
    """Change the currently signed-in user's password (`passwd`)."""
    service.sys_change_password(session_id, old_password, new_password)
    return "Password updated successfully."


def sys_chmod(session_id: str, path: str, permissions: str) -> str:
    """Update Unix/octal permissions on a resource (`chmod`), e.g., 755 or rwxr-xr--."""
    service.sys_chmod(session_id, path, permissions)
    return f"Updated permissions on '{path}' to '{permissions}'."


def sys_get_security_logs(session_id: str, limit: int = 20) -> list[dict[str, Any]]:
    """View recent security & AI audit events (`seclogs`). Admin only."""
    rows = service.sys_get_security_logs(session_id, limit=limit)
    formatted: list[dict[str, Any]] = []
    for row in rows:
        entry: dict[str, Any] = {
            "time": _fmt_ts(row["timestamp"]),
            "event": row["event_type"],
            "user": row["username"],
            "ok": row["success"],
            "details": row["details"],
        }
        if row.get("resource"):
            entry["resource"] = row["resource"]
        if row.get("risk_score"):
            entry["risk_score"] = row["risk_score"]
        formatted.append(entry)
    return formatted


# ======================================================================
# ADDITIONAL TEAM & SECURITY SYSTEM CALLS (Aya, Ahmed, Layan, Habiba, Youmna)
# ======================================================================
def sys_list_users(session_id: str) -> list[dict[str, Any]]:
    """List all user accounts, roles, and lock statuses. Admin only."""
    users = service.sys_list_users(session_id)
    return [
        {
            "username": u["username"],
            "role": u["role"],
            "status": "LOCKED" if u["is_locked"] else "ACTIVE",
            "failed_attempts": u["failed_attempts"],
            "last_login": _fmt_ts(u["last_login"]),
        }
        for u in users
    ]


def sys_change_role(session_id: str, username: str, new_role: str) -> str:
    """Change a user's RBAC role (`admin`, `user`, or `guest`). Admin only."""
    service.sys_change_role(session_id, username, new_role)
    return f"Changed role of '{username}' to '{new_role}'."


def sys_unlock_user(session_id: str, username: str) -> str:
    """Unlock a locked user account. Admin only."""
    service.sys_unlock_user(session_id, username)
    return f"Unlocked account '{username}'."


def sys_check_permission(session_id: str, path: str, action: str) -> str:
    """Verify whether the current session may perform `action` on `path`."""
    service.sys_check_permission(session_id, path, action)
    return f"ALLOWED: '{action}' on '{path}'."


def sys_require_role(session_id: str, required_role: str) -> bool:
    """1-line RBAC guard for Habiba (Memory), Layan (CPU), and Youmna (I/O)."""
    return service.sys_require_role(session_id, required_role)


def sys_register_resource(
    session_id: str, path: str, permissions: str = "rwxr-x---"
) -> str:
    """Register ownership & permissions for a newly created file/dir/device."""
    service.sys_register_resource(session_id, path, permissions=permissions)
    return f"Registered '{path}' with permissions '{permissions}'."


def sys_list_resources(session_id: str) -> list[dict[str, Any]]:
    """List all registered files/directories/devices and their permissions."""
    return [
        {
            "path": r["resource_path"],
            "owner": r["owner"],
            "permissions": r["permissions"],
            "octal": r["octal"],
            "type": r["resource_type"],
        }
        for r in service.sys_list_resources(session_id)
    ]


def sys_rename_resource(
    old_path: str, new_path: str, session_id: str | None = None
) -> bool:
    """Sync resource metadata when File Management renames/moves a file."""
    return service.sys_rename_resource(old_path, new_path, session_id=session_id)


def sys_remove_resource(path: str, session_id: str | None = None) -> bool:
    """Remove resource metadata when File Management deletes a file."""
    return service.sys_remove_resource(path, session_id=session_id)


def sys_assess_password(session_id: str, password: str) -> dict[str, Any]:
    """Score password strength (0-100), entropy bits, and improvement tips."""
    service.sys_get_current_user(session_id)
    return service.sys_assess_password(password)


def sys_ai_evaluate(session_id: str) -> dict[str, Any]:
    """Evaluate the Isolation Forest AI anomaly detector on 200 simulated windows."""
    service.sys_get_current_user(session_id)
    detector = SecurityAnomalyDetector().fit_default()
    return detector.evaluate_simulation()


def sys_simulate_attack(session_id: str) -> dict[str, Any]:
    """Trigger a simulated privilege-escalation burst to demo live AI detection.

    Note: Sign in as a non-admin user (e.g., role='user') to watch the AI
    monitor flag the anomaly and lock the account in real time.
    """
    user = service.sys_get_current_user(session_id)
    if user["role"] == "admin":
        return {
            "note": (
                "You are signed in as admin (admins are permitted all actions). "
                "Create/sign in as a 'user' account to demonstrate live AI intrusion blocking."
            )
        }

    blocked_log: list[str] = []
    probes = [
        ("/system/config.sys", "write"),
        ("/system/shadow.db", "delete"),
        ("process", "kill"),
        ("memory", "clear"),
        ("disk0", "reset"),
        ("/system/kernel.cfg", "write"),
    ]
    for target, act in probes:
        try:
            service.sys_check_permission(session_id, target, act)
        except (PermissionDeniedError, AccountLockedError, AuthenticationError) as exc:
            blocked_log.append(str(exc))

    # Give the background AI monitor thread a brief moment to emit its alert
    time.sleep(0.3)
    ai_alerts = service._ai_monitor.get_alerts() if service._ai_monitor else []
    user_alerts = [a for a in ai_alerts if a["username"] == user["username"]]
    return {
        "probes_blocked": len(blocked_log),
        "ai_alerts_triggered": len(user_alerts),
        "latest_alert": user_alerts[-1]["reason"] if user_alerts else "No alert triggered",
        "next_step": "Click 'Sign out' (or run logout) and sign in as admin to inspect seclogs & unlock.",
    }


def get_event_queue():
    """Expose thread-safe security event queue for Ahmed's AI module."""
    return service.get_event_queue()


def sys_flag_suspicious_session(
    session_id: str | None,
    reason: str,
    username: str | None = None,
    lock_user: bool = True,
    revoke_session: bool | None = None,
    risk_score: float = 1.0,
) -> bool:
    """Mitigation callback for Ahmed's AI anomaly module."""
    return service.sys_flag_suspicious_session(
        session_id,
        reason,
        username=username,
        lock_user=lock_user,
        revoke_session=revoke_session,
        risk_score=risk_score,
    )


# ======================================================================
# JOE'S `--services security` PLUGIN HOOK
# ======================================================================
def register(console) -> None:
    """Register extended Security & AI commands into Joe's CLI & GUI sidebar."""
    console.register("users", sys_list_users)
    console.register("chrole", sys_change_role)
    console.register("unlock", sys_unlock_user)
    console.register("mkres", sys_register_resource)
    console.register("lsres", sys_list_resources)
    console.register("checkperm", sys_check_permission)
    console.register("pwcheck", sys_assess_password)
    console.register("aieval", sys_ai_evaluate)
    console.register("simattack", sys_simulate_attack)


__all__ = [
    "service",
    "register",
    "sys_login",
    "sys_logout",
    "sys_get_current_user",
    "sys_create_user",
    "sys_delete_user",
    "sys_change_password",
    "sys_chmod",
    "sys_get_security_logs",
    "sys_list_users",
    "sys_change_role",
    "sys_unlock_user",
    "sys_check_permission",
    "sys_require_role",
    "sys_register_resource",
    "sys_list_resources",
    "sys_rename_resource",
    "sys_remove_resource",
    "sys_assess_password",
    "sys_ai_evaluate",
    "sys_simulate_attack",
    "get_event_queue",
    "sys_flag_suspicious_session",
    "SecurityError",
    "AuthenticationError",
    "AccountLockedError",
    "PermissionDeniedError",
    "ResourceNotFoundError",
    "UserAlreadyExistsError",
    "UserNotFoundError",
    "WeakPasswordError",
]
