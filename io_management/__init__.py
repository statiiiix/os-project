from __future__ import annotations
import threading
from typing import Any, Optional
from .ai_scheduler import AIScheduler
from .io_manager import IOManager
from .io_models import DeviceType, IORequest, RequestStatus
_SHARED_LOCK = threading.Lock()
_SHARED_MANAGER: Optional[IOManager] = None
def _try_get_kernel() -> Optional[Any]:
    try:
        import cpu_scheduling_ipc as kernel

        return kernel
    except Exception:
        return None
def _log_kernel_event(text: str, level: str = "info") -> None:
    kernel = _try_get_kernel()
    if kernel is not None and hasattr(kernel, "logEvent"):
        try:
            kernel.logEvent(text, level="warning" if level == "warn" else level)   # the dashboard's name for it
        except Exception:
            pass
def getSharedIoManager() -> IOManager:
    """
    Returns the single OS-wide IOManager instance (thread-safe lazy init)
    pre-registered with disk0, net0, printer0, and console0.
    """
    global _SHARED_MANAGER
    if _SHARED_MANAGER is not None:
        return _SHARED_MANAGER
    with _SHARED_LOCK:
        if _SHARED_MANAGER is None:
            scheduler = AIScheduler(mode="AI", learning_rate=0.06)
            mgr = IOManager(
                scheduler=scheduler,
                enable_prefetch=True,
                event_logger=_log_kernel_event,
            )
            mgr.register_device(
                device_id="disk0",
                device_type=DeviceType.DISK,
                base_latency_sec=0.004,
                kb_per_sec=14000.0,
                write_multiplier=1.40,
                max_queue_size=32,
                schedule_policy="AI",
            )
            mgr.register_device(
                device_id="net0",
                device_type=DeviceType.NET,
                base_latency_sec=0.003,
                kb_per_sec=25000.0,
                write_multiplier=1.15,
                max_queue_size=32,
                schedule_policy="AI",
            )
            mgr.register_device(
                device_id="printer0",
                device_type=DeviceType.PRINTER,
                base_latency_sec=0.015,
                kb_per_sec=4000.0,
                write_multiplier=1.25,
                max_queue_size=16,
                schedule_policy="FCFS",
            )
            mgr.register_device(
                device_id="console0",
                device_type=DeviceType.CONSOLE,
                base_latency_sec=0.001,
                kb_per_sec=64000.0,
                write_multiplier=1.0,
                max_queue_size=64,
                schedule_policy="FCFS",
            )
            _SHARED_MANAGER = mgr
            # Also expose on scheduler/IPC module if present so everyone shares one instance
            kernel = _try_get_kernel()
            if kernel is not None and hasattr(kernel, "ioManager"):
                try:
                    setattr(kernel, "ioManager", mgr)
                except Exception:
                    pass
    return _SHARED_MANAGER
def register(console: Any = None) -> None:
    getSharedIoManager()
    kernel = _try_get_kernel()
    if kernel is not None:
        if hasattr(kernel, "registerApp"):
            try:
                kernel.registerApp(
                    "Print job",
                    "Sends a document to the printer",
                    "cpu:1, io:printer0:8, cpu:1",
                )
                kernel.registerApp(
                    "Backup",
                    "Reads the disk heavily to back up files",
                    "io:disk0:12, io:disk0:12, cpu:1, io:disk0:12",
                )
            except Exception:
                pass
        if hasattr(kernel, "logEvent"):
            try:
                kernel.logEvent("I/O management service is ready.", level="info")
            except Exception:
                pass
__all__ = [
    "IOManager",
    "AIScheduler",
    "DeviceType",
    "IORequest",
    "RequestStatus",
    "getSharedIoManager",
    "register",
]