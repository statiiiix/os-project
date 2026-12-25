from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum
import threading
import time
import uuid
from typing import Any, Callable, Dict, List, Optional
class DeviceType(str, Enum):
    DISK = "DISK"
    NET = "NET"
    PRINTER = "PRINTER"
    CONSOLE = "CONSOLE"
class RequestStatus(str, Enum):
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
@dataclass
class IORequest:
    pid: int
    device_id: str
    op_type: str
    size_kb: int
    priority: int = 5
    block_id: Optional[int] = None
    request_id: str = field(default_factory=lambda: uuid.uuid4().hex[:10])
    status: str = RequestStatus.QUEUED.value
    error_msg: Optional[str] = None
    created_at: float = field(default_factory=time.monotonic)
    started_at: Optional[float] = None
    finished_at: Optional[float] = None
    is_prefetch: bool = False
    callback: Optional[Callable[["IORequest"], None]] = field(default=None, repr=False)
    done_event: threading.Event = field(default_factory=threading.Event, repr=False)
    @property
    def wait_ms(self) -> float:
        end = self.started_at if self.started_at is not None else time.monotonic()
        return max(0.0, (end - self.created_at) * 1000.0)
    @property
    def turnaround_ms(self) -> float:
        if self.finished_at is None:
            return 0.0
        return max(0.0, (self.finished_at - self.created_at) * 1000.0)
    def to_dict(self) -> Dict[str, Any]:
        return {
            "request_id": self.request_id,
            "pid": self.pid,
            "device_id": self.device_id,
            "op_type": self.op_type,
            "operation": self.op_type,
            "size_kb": self.size_kb,
            "priority": self.priority,
            "block_id": self.block_id,
            "status": self.status.value if hasattr(self.status, "value") else self.status,
            "error_msg": self.error_msg,
            "error": self.error_msg,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "completed_at": self.finished_at,
            "wait_ms": round(self.wait_ms, 3),
            "turnaround_ms": round(self.turnaround_ms, 3),
            "is_prefetch": self.is_prefetch,
            "prefetch": self.is_prefetch,
        }
@dataclass
class DeviceConfig:
    device_id: str
    device_type: DeviceType
    base_latency_sec: float = 0.004
    kb_per_sec: float = 14000.0
    write_multiplier: float = 1.35
    max_queue_size: int = 32
    schedule_policy: str = "AI"  # "FCFS", "SSTF", "AI"
@dataclass
class DeviceRuntime:
    config: DeviceConfig
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    queue: List[IORequest] = field(default_factory=list)
    faulted: bool = False
    state: str = "IDLE"  # "IDLE", "BUSY", "FAULTED"
    active_request_id: Optional[str] = None
    last_block_id: Optional[int] = None
    completed_count: int = 0
    failed_count: int = 0
    prefetch_completed_count: int = 0
    total_busy_sec: float = 0.0
    wait_samples_ms: List[float] = field(default_factory=list)
    turnaround_samples_ms: List[float] = field(default_factory=list)
    created_at: float = field(default_factory=time.monotonic)
    def record_wait(self, wait_ms: float) -> None:
        self.wait_samples_ms.append(wait_ms)
        if len(self.wait_samples_ms) > 256:
            del self.wait_samples_ms[:128]
    def record_turnaround(self, turnaround_ms: float) -> None:
        self.turnaround_samples_ms.append(turnaround_ms)
        if len(self.turnaround_samples_ms) > 256:
            del self.turnaround_samples_ms[:128]
    @property
    def avg_wait_ms(self) -> float:
        if not self.wait_samples_ms:
            return 0.0
        return sum(self.wait_samples_ms) / len(self.wait_samples_ms)
    def to_dict(self) -> Dict[str, Any]:
        elapsed = max(1e-6, time.monotonic() - self.created_at)
        util_pct = min(100.0, (self.total_busy_sec / elapsed) * 100.0)
        return {
            "device_id": self.config.device_id,
            "device_type": self.config.device_type.value,
            "state": "FAULTED" if self.faulted else self.state,
            "queue_len": len(self.queue),
            "active_request_id": self.active_request_id,
            "completed_count": self.completed_count,
            "failed_count": self.failed_count,
            "avg_wait_ms": round(self.avg_wait_ms, 2),
            "utilization_pct": round(util_pct, 1),
        }
