"""Team OS integration for I/O Management (Youmna's ``io_management`` package).

Plugs the I/O manager into the team console through its ``--services`` hook:
    python3 -m gui cli --services io_service

Commands:
    iodevs                                          list the virtual devices
    io <device> <operation> <size_kb> [priority] [block]   run a READ or WRITE
    iostat <request_id>                             details of one request
    iolog [limit]                                   recent requests
    iometrics                                       waiting and service times
    iosched <mode>                                  AI, SSTF or FCFS (admin only)
    iofault <device> <faulty>                       simulate a fault (admin only)
"""

from __future__ import annotations

import atexit
from typing import Any

import io_management
from io_management import AIScheduler, IOManager, RequestStatus

MAX_SIZE_KB = 10_240      # keeps one command from freezing the shared console
WAIT_SECONDS = 15.0
CONSOLE_PID = 1

_security = None          # set by register(); the console's security backend
_manager: IOManager | None = None


def _role(session_id: str) -> str | None:
    """Validate the session with the security backend and return its role."""
    user = _security.sys_get_current_user(session_id=session_id)
    if isinstance(user, dict):
        return user.get("role")
    return _security.sys_get_current_role(session_id=session_id)


def _require_admin(session_id: str) -> None:
    if _role(session_id) != "admin":
        raise PermissionError("Administrator access required.")


def sys_io_devices(session_id: str) -> list[dict[str, Any]]:
    """State, queue length and utilization of every virtual device."""
    _role(session_id)
    return _manager.get_device_table()


def sys_io_submit(session_id: str, device: str, operation: str, size_kb: int,
                  priority: int = 5, block: int = -1) -> dict[str, Any]:
    """Submit an I/O request and wait for it (block -1 means no block number)."""
    _role(session_id)
    operation = operation.strip().upper()
    if operation not in ("READ", "WRITE"):
        raise ValueError("operation must be read or write.")
    if not 1 <= size_kb <= MAX_SIZE_KB:
        raise ValueError(f"size_kb must be between 1 and {MAX_SIZE_KB}.")
    request = _manager.submit_io(
        pid=CONSOLE_PID, device_id=device, op_type=operation, size_kb=size_kb,
        priority=priority, block_id=None if block < 0 else block, timeout=WAIT_SECONDS)
    if request.status == RequestStatus.FAILED:
        raise OSError(request.error_msg)
    return _manager.get_io_status(request.request_id)


def sys_io_status(session_id: str, request_id: str) -> dict[str, Any]:
    """Status and timing of one request."""
    _role(session_id)
    status = _manager.get_io_status(request_id.strip())
    if status is None:
        raise ValueError(f"No I/O request with id {request_id}.")
    return status


def sys_io_logs(session_id: str, limit: int = 20) -> list[dict[str, Any]]:
    """Most recent completed and failed requests."""
    _role(session_id)
    if not 1 <= limit <= 500:
        raise ValueError("limit must be between 1 and 500.")
    return _manager.get_recent_logs(limit)


def sys_io_metrics(session_id: str) -> dict[str, Any]:
    """Average wait, service and turnaround times, and throughput."""
    _role(session_id)
    return _manager.get_metrics_snapshot()


def sys_io_scheduler(session_id: str, mode: str) -> str:
    """Choose how every device picks its next request: AI, SSTF or FCFS. Admin only."""
    _require_admin(session_id)
    mode = mode.strip().upper()
    if mode not in AIScheduler.VALID_MODES:
        raise ValueError(f"mode must be one of: {', '.join(AIScheduler.VALID_MODES)}.")
    _manager.set_all_policies(mode)
    return f"I/O scheduler is now {mode}."


def sys_io_fault(session_id: str, device: str, faulty: bool) -> str:
    """Simulate (true) or clear (false) a device fault. Admin only."""
    _require_admin(session_id)
    _manager.set_device_fault(device, faulty)
    return f"Device '{device}' is now {'faulty' if faulty else 'working'}."


def register(console) -> None:
    """Start the virtual devices and add the I/O commands to the team console."""
    global _security, _manager
    _security = console.security
    shared = getattr(io_management, "getSharedIoManager", None)
    if shared is not None:                # the devices that the apps use, so a fault here reaches them
        _manager = shared()
        io_management.register(console)   # adds the I/O apps to the launcher
    elif _manager is None:
        _manager = IOManager()
        _manager.register_device("disk0", "DISK")
        _manager.register_device("net0", "NET", base_latency_sec=0.002, kb_per_sec=25000.0)
        _manager.register_device("printer0", "PRINTER", base_latency_sec=0.02)
        _manager.register_device("console0", "CONSOLE", base_latency_sec=0.001)
        atexit.register(_manager.shutdown)
    console.register("iodevs", sys_io_devices)
    console.register("io", sys_io_submit)
    console.register("iostat", sys_io_status)
    console.register("iolog", sys_io_logs)
    console.register("iometrics", sys_io_metrics)
    console.register("iosched", sys_io_scheduler, admin_only=True)
    console.register("iofault", sys_io_fault, admin_only=True)
