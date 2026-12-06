"""Lightweight Mock Security Service for teammates testing UI/File integration early.

Exposes the exact same system call signatures as SecurityService.
Teammates can swap `MockSecurityService` -> `SecurityService` with a 1-line import change.
"""

from __future__ import annotations

import queue
import time
from typing import Any


class MockSecurityService:
    """Drop-in mock matching SecurityService's public API."""

    def __init__(self) -> None:
        self._event_queue: queue.Queue[dict[str, Any]] = queue.Queue()

    def sys_login(self, username: str, password: str) -> dict[str, Any]:
        role = "admin" if username == "admin" else "user"
        return {
            "session_id": f"mock-session-{username}",
            "username": username,
            "role": role,
            "login_time": time.time(),
            "last_activity": time.time(),
        }

    def sys_logout(self, session_id: str) -> bool:
        return True

    def sys_get_current_user(self, session_id: str) -> dict[str, Any]:
        return {"session_id": session_id, "username": "admin", "role": "admin"}

    def sys_create_user(
        self, admin_session: str, username: str, password: str, role: str = "user"
    ) -> bool:
        return True

    def sys_delete_user(self, admin_session: str, username: str) -> bool:
        return True

    def sys_change_password(
        self, session_id: str, old_password: str, new_password: str
    ) -> bool:
        return True

    def sys_check_permission(self, session_id: str, resource: str, action: str) -> bool:
        return True

    def sys_require_role(self, session_id: str, required_role: str) -> bool:
        return True

    def sys_register_resource(
        self,
        session_id: str,
        resource: str,
        permissions: str = "rwxr-x---",
        resource_type: str = "file",
    ) -> bool:
        return True

    def sys_chmod(self, session_id: str, resource: str, permissions: str) -> bool:
        return True

    def sys_rename_resource(
        self, old_path: str, new_path: str, session_id: str | None = None
    ) -> bool:
        return True

    def sys_remove_resource(self, resource: str, session_id: str | None = None) -> bool:
        return True

    def sys_get_security_logs(
        self, admin_session: str, limit: int = 50, event_type: str | None = None
    ) -> list[dict[str, Any]]:
        return []

    def get_event_queue(self) -> queue.Queue[dict[str, Any]]:
        return self._event_queue

    def sys_flag_suspicious_session(
        self, session_id: str | None, reason: str, **kwargs: Any
    ) -> bool:
        return True
