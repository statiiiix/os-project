from __future__ import annotations
import heapq
import threading
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable, Dict, List, Optional, Tuple
class DeviceType(str, Enum):
    DISK = "DISK"
    PRINTER = "PRINTER"
    NET = "NET"
    CONSOLE = "CONSOLE"
class DeviceState(str, Enum):
    IDLE = "IDLE"
    BUSY = "BUSY"
    ERROR = "ERROR"
class RequestStatus(str, Enum):
    SUBMITTED = "SUBMITTED"
    QUEUED = "QUEUED"
    IN_PROGRESS = "IN_PROGRESS"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    PREFETCHED = "PREFETCHED"
@dataclass
class IORequest:
    request_id: int
    pid: int
    device_id: str
    op_type: str  # "READ" or "WRITE"
    size_kb: int
    priority: int = 5  # 1 (highest priority) to 10 (lowest priority)
    block_id: Optional[int] = None
    arrival_time: float = field(default_factory=time.perf_counter)
    start_time: Optional[float] = None
    end_time: Optional[float] = None
    status: RequestStatus = RequestStatus.SUBMITTED
    error_msg: Optional[str] = None
    is_prefetch: bool = False
    callback: Optional[Callable[[IORequest], None]] = field(default=None, repr=False)
    done_event: threading.Event = field(default_factory=threading.Event, repr=False)
    def __post_init__(self) -> None:
        self.op_type = self.op_type.upper().strip()
    @property
    def wait_time_ms(self) -> float:
        if self.start_time is None:
            return 0.0
        return max(0.0, (self.start_time - self.arrival_time) * 1000.0)
    @property
    def service_time_ms(self) -> float:
        if self.start_time is None or self.end_time is None:
            return 0.0
        return max(0.0, (self.end_time - self.start_time) * 1000.0)
    @property
    def turnaround_time_ms(self) -> float:
        if self.end_time is None:
            return 0.0
        return max(0.0, (self.end_time - self.arrival_time) * 1000.0)
    def mark_started(self, now: Optional[float] = None) -> None:
        self.start_time = time.perf_counter() if now is None else now
        self.status = RequestStatus.IN_PROGRESS
    def mark_completed(self, now: Optional[float] = None) -> None:
        self.end_time = time.perf_counter() if now is None else now
        self.status = RequestStatus.COMPLETED
        self.done_event.set()
        if self.callback:
            self.callback(self)
    def mark_failed(self, reason: str, now: Optional[float] = None) -> None:
        self.end_time = time.perf_counter() if now is None else now
        self.status = RequestStatus.FAILED
        self.error_msg = reason
        self.done_event.set()
        if self.callback:
            self.callback(self)
    def to_dict(self) -> Dict[str, Any]:
        return {
            "request_id": self.request_id,
            "pid": self.pid,
            "device_id": self.device_id,
            "op_type": self.op_type,
            "size_kb": self.size_kb,
            "block_id": self.block_id,
            "priority": self.priority,
            "status": self.status.value,
            "is_prefetch": self.is_prefetch,
            "wait_time_ms": round(self.wait_time_ms, 2),
            "service_time_ms": round(self.service_time_ms, 2),
            "turnaround_time_ms": round(self.turnaround_time_ms, 2),
            "error_msg": self.error_msg,
        }
@dataclass
class VirtualDevice:
    device_id: str
    device_type: DeviceType
    base_latency_sec: float = 0.005
    kb_per_sec: float = 10000.0
    write_multiplier: float = 1.35
    state: DeviceState = DeviceState.IDLE
    active_request: Optional[IORequest] = None
    last_block_id: Optional[int] = None
    # Min-heap entries: (dispatch_score, request_id, IORequest)
    queue: List[Tuple[float, int, IORequest]] = field(default_factory=list)
    completed_count: int = 0
    failed_count: int = 0
    total_busy_sec: float = 0.0
    cond: threading.Condition = field(default_factory=threading.Condition, repr=False)
    worker_thread: Optional[threading.Thread] = field(default=None, repr=False)
    running: bool = True
    def enqueue_locked(self, score: float, req: IORequest) -> None:
        req.status = RequestStatus.QUEUED
        heapq.heappush(self.queue, (score, req.request_id, req))
    def dequeue_locked(self) -> Optional[IORequest]:
        if not self.queue:
            return None
        _, _, req = heapq.heappop(self.queue)
        return req
    def replace_queue_locked(self, items: List[Tuple[float, int, IORequest]]) -> None:
        heapq.heapify(items)
        self.queue = items
    def queue_length_locked(self) -> int:
        return len(self.queue)
    def utilization_pct(self, elapsed_sec: float) -> float:
        if elapsed_sec <= 0:
            return 0.0
        return min(100.0, (self.total_busy_sec / elapsed_sec) * 100.0)
    def to_status_dict(self, elapsed_sec: float) -> Dict[str, Any]:
        with self.cond:
            active_id = self.active_request.request_id if self.active_request else None
            q_len = len(self.queue)
            state_val = self.state.value
            completed = self.completed_count
            failed = self.failed_count
        return {
            "device_id": self.device_id,
            "device_type": self.device_type.value,
            "state": state_val,
            "queue_len": q_len,
            "active_request_id": active_id,
            "completed_count": completed,
            "failed_count": failed,
            "utilization_pct": round(self.utilization_pct(elapsed_sec), 1),
        }
      Add io_models.py
