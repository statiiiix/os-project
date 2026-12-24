from __future__ import annotations
import threading
import time
from typing import Any, Callable, Dict, List, Optional
from .ai_scheduler import AIScheduler
from .io_models import (
    DeviceConfig,
    DeviceRuntime,
    DeviceType,
    IORequest,
    RequestStatus,
)
class IOManager:
    """
    Thread-safe I/O subsystem using DeviceRuntime queues, bounded queue limits,
    fault/repair handling, and AI/SSTF/FCFS scheduling policies.
    """
    def __init__(
        self,
        scheduler: Optional[AIScheduler] = None,
        enable_prefetch: bool = True,
        default_queue_limit: int = 32,
        event_logger: Optional[Callable[[str, str], None]] = None,
    ) -> None:
        self.scheduler = scheduler if scheduler is not None else AIScheduler(mode="AI")
        self.enable_prefetch = bool(enable_prefetch)
        self.default_queue_limit = max(1, int(default_queue_limit))
        self._event_logger = event_logger
        self.devices: Dict[str, DeviceRuntime] = {}
        self._workers: Dict[str, threading.Thread] = {}
        self._wake_events: Dict[str, threading.Event] = {}
        self._stop_event = threading.Event()
        self._printer_milestones: set[int] = set()
        self.requests: Dict[str, IORequest] = {}
        self.completed_requests: List[IORequest] = []
        self.failed_requests: List[IORequest] = []
        self._state_lock = threading.Lock()
        self._start_time = time.monotonic()
    def set_event_logger(self, event_logger: Optional[Callable[[str, str], None]]) -> None:
        with self._state_lock:
            self._event_logger = event_logger
    def _log_event(self, text: str, level: str = "info") -> None:
        with self._state_lock:
            logger = self._event_logger
        if logger is None:
            return
        try:
            logger(text, level)
        except Exception:
            pass
    def _invoke_callback_safe(self, req: IORequest) -> None:
        cb = req.callback
        if cb is None:
            return
        try:
            cb(req)
        except Exception:
            pass
    def _finish_request(
        self,
        req: IORequest,
        status: RequestStatus,
        finished_at: float,
        error_msg: Optional[str] = None,
    ) -> None:
        req.status = status.value
        req.error_msg = error_msg
        req.finished_at = finished_at
        req.done_event.set()
    def register_device(
        self,
        device_id: str,
        device_type: DeviceType | str,
        base_latency_sec: float = 0.004,
        kb_per_sec: float = 14000.0,
        write_multiplier: float = 1.35,
        max_queue_size: Optional[int] = None,
        schedule_policy: Optional[str] = None,
    ) -> DeviceRuntime:
        dtype = (
            device_type
            if isinstance(device_type, DeviceType)
            else DeviceType(str(device_type).upper().strip())
        )
        policy = (schedule_policy or self.scheduler.mode or "AI").upper().strip()
        cfg = DeviceConfig(
            device_id=device_id,
            device_type=dtype,
            base_latency_sec=float(base_latency_sec),
            kb_per_sec=float(kb_per_sec),
            write_multiplier=float(write_multiplier),
            max_queue_size=(
                self.default_queue_limit
                if max_queue_size is None
                else max(1, int(max_queue_size))
            ),
            schedule_policy=policy,
        )
        runtime = DeviceRuntime(config=cfg)
        wake = threading.Event()
        with self._state_lock:
            if device_id in self.devices:
                raise ValueError(f"Device '{device_id}' is already registered.")
            self.devices[device_id] = runtime
            self._wake_events[device_id] = wake
            worker = threading.Thread(
                target=self._device_worker,
                args=(runtime, wake),
                name=f"IO-Worker-{device_id}",
                daemon=True,
            )
            self._workers[device_id] = worker
        worker.start()
        return runtime
    def set_all_policies(self, policy: str) -> None:
        normalized = (policy or "AI").upper().strip()
        if normalized not in AIScheduler.VALID_MODES:
            normalized = "AI"
        self.scheduler.mode = normalized
        with self._state_lock:
            runtimes = list(self.devices.values())
        for rt in runtimes:
            with rt.lock:
                rt.config.schedule_policy = normalized
            wake = self._wake_events.get(rt.config.device_id)
            if wake is not None:
                wake.set()
    def set_device_fault(self, device_id: str, is_faulty: bool) -> None:
        with self._state_lock:
            rt = self.devices.get(device_id)
            wake = self._wake_events.get(device_id)
        if rt is None:
            raise ValueError(f"Unknown device '{device_id}'.")
        with rt.lock:
            rt.faulted = bool(is_faulty)
            rt.state = "FAULTED" if rt.faulted else ("BUSY" if rt.active_request_id else "IDLE")
            q_len = len(rt.queue)
        if wake is not None:
            wake.set()
        if is_faulty:
            self._log_event(
                f"The {device_id} is broken; new and running requests may fail or wait.",
                "warn",
            )
        else:
            if device_id in ("printer", "printer0"):
                self._printer_milestones.clear()
            self._log_event(
                f"The {device_id} has been repaired ({q_len} jobs waiting).",
                "info",
            )
    def _enqueue_request(
        self,
        rt: DeviceRuntime,
        pid: int,
        op_type: str,
        size_kb: int,
        priority: int,
        block_id: Optional[int],
        is_prefetch: bool,
        callback: Optional[Callable[[IORequest], None]],
    ) -> tuple[IORequest, bool]:
        req = IORequest(
            pid=pid,
            device_id=rt.config.device_id,
            op_type=str(op_type).upper().strip(),
            size_kb=int(size_kb),
            priority=int(priority),
            block_id=block_id,
            is_prefetch=is_prefetch,
            callback=callback,
        )
        with self._state_lock:
            self.requests[req.request_id] = req
        rejected_reason: Optional[str] = None
        q_len_after = 0
        with rt.lock:
            if rt.faulted:
                rejected_reason = f"The {rt.config.device_id} is broken right now."
            elif len(rt.queue) >= rt.config.max_queue_size:
                rejected_reason = f"The {rt.config.device_id} queue is full; try again in a moment."
            else:
                rt.queue.append(req)
                q_len_after = len(rt.queue)
        if rejected_reason is not None:
            self._finish_request(
                req=req,
                status=RequestStatus.FAILED,
                finished_at=time.monotonic(),
                error_msg=rejected_reason,
            )
            with self._state_lock:
                self.failed_requests.append(req)
            with rt.lock:
                rt.failed_count += 1
            self._log_event(rejected_reason, "warn")
            return req, False
        wake = self._wake_events.get(rt.config.device_id)
        if wake is not None:
            wake.set()
        if rt.config.device_id in ("printer", "printer0") and q_len_after in (6, 12, 20):
            if q_len_after not in self._printer_milestones:
                self._printer_milestones.add(q_len_after)
                self._log_event(f"The printer has {q_len_after} jobs waiting.", "info")
        return req, True
    def submit_io(
        self,
        pid: int,
        device_id: str,
        op_type: str,
        size_kb: int,
        priority: int = 5,
        block_id: Optional[int] = None,
        blocking: bool = True,
        timeout: Optional[float] = None,
        callback: Optional[Callable[[IORequest], None]] = None,
    ) -> IORequest:
        if size_kb <= 0:
            raise ValueError("size_kb must be a positive integer.")
        if not (1 <= priority <= 10):
            raise ValueError("priority must be between 1 (highest) and 10 (lowest).")
        with self._state_lock:
            rt = self.devices.get(device_id)
        if rt is None:
            raise ValueError(f"Unknown device '{device_id}'.")
        req, enqueued = self._enqueue_request(
            rt=rt,
            pid=pid,
            op_type=op_type,
            size_kb=size_kb,
            priority=priority,
            block_id=block_id,
            is_prefetch=False,
            callback=callback,
        )
        if not enqueued:
            self._invoke_callback_safe(req)
            return req
        if self.enable_prefetch and req.op_type == "READ" and req.block_id is not None:
            with rt.lock:
                q_len = len(rt.queue)
                faulted = rt.faulted
                max_q = rt.config.max_queue_size
            if not faulted and q_len < max(1, max_q // 2):
                next_block = req.block_id + 1
                pf_req, pf_ok = self._enqueue_request(
                    rt=rt,
                    pid=pid,
                    op_type="READ",
                    size_kb=size_kb,
                    priority=min(10, priority + 3),
                    block_id=next_block,
                    is_prefetch=True,
                    callback=None,
                )
                if not pf_ok:
                    self._invoke_callback_safe(pf_req)
        if blocking:
            wait_timeout = 10.0 if timeout is None else max(0.01, float(timeout))
            req.done_event.wait(timeout=wait_timeout)
        return req
    def flood_device(
        self,
        device_id: str,
        count: int = 24,
        size_kb: int = 256,
        op_type: str = "WRITE",
    ) -> Dict[str, int]:
        with self._state_lock:
            if device_id not in self.devices:
                raise ValueError(f"Unknown device '{device_id}'.")
        accepted = 0
        rejected = 0
        for i in range(max(1, int(count))):
            req = self.submit_io(
                pid=900 + (i % 6),
                device_id=device_id,
                op_type=op_type,
                size_kb=size_kb,
                priority=6,
                block_id=None,
                blocking=False,
            )
            if req.status == RequestStatus.FAILED.value:
                rejected += 1
            else:
                accepted += 1
        self._log_event(
            f"Flooded {device_id}: {accepted} queued, {rejected} rejected.",
            "warn" if rejected else "info",
        )
        return {"accepted": accepted, "rejected": rejected}
    def _simulate_duration_sec(self, cfg: DeviceConfig, req: IORequest) -> float:
        op_mult = cfg.write_multiplier if req.op_type == "WRITE" else 1.0
        transfer = req.size_kb / max(cfg.kb_per_sec, 1.0)
        return min(0.25, max(0.001, (cfg.base_latency_sec + transfer) * op_mult))
    def _device_worker(self, rt: DeviceRuntime, wake: threading.Event) -> None:
        dev_id = rt.config.device_id
        while not self._stop_event.is_set():
            wake.wait(timeout=0.2)
            wake.clear()
            while not self._stop_event.is_set():
                with rt.lock:
                    if rt.faulted or not rt.queue:
                        rt.state = "FAULTED" if rt.faulted else "IDLE"
                        break
                    idx = self.scheduler.select_next_index(
                        device_id=dev_id,
                        queue=rt.queue,
                        last_block_id=rt.last_block_id,
                        policy_override=rt.config.schedule_policy,
                    )
                    if idx < 0 or idx >= len(rt.queue):
                        break
                    req = rt.queue.pop(idx)
                    req.started_at = time.monotonic()
                    req.status = RequestStatus.RUNNING.value
                    rt.active_request_id = req.request_id
                    rt.state = "BUSY"
                    wait_ms = req.wait_ms
                    cfg_copy = rt.config
                rt.record_wait(wait_ms)
                duration = self._simulate_duration_sec(cfg_copy, req)
                time.sleep(duration)
                finished = time.monotonic()
                with rt.lock:
                    faulted_during = rt.faulted
                    rt.active_request_id = None
                    rt.total_busy_sec += duration
                    if not faulted_during and req.block_id is not None:
                        rt.last_block_id = req.block_id
                    if faulted_during:
                        rt.failed_count += 1
                    else:
                        rt.completed_count += 1
                        if req.is_prefetch:
                            rt.prefetch_completed_count += 1
                    rt.state = "FAULTED" if rt.faulted else ("IDLE" if not rt.queue else "BUSY")
                if faulted_during:
                    self._finish_request(
                        req=req,
                        status=RequestStatus.FAILED,
                        finished_at=finished,
                        error_msg=f"The {dev_id} broke while handling this request.",
                    )
                    with self._state_lock:
                        self.failed_requests.append(req)
                    self.scheduler.observe_outcome(dev_id, req, success=False)
                else:
                    self._finish_request(
                        req=req,
                        status=RequestStatus.COMPLETED,
                        finished_at=finished,
                    )
                    rt.record_turnaround(req.turnaround_ms)
                    with self._state_lock:
                        self.completed_requests.append(req)
                    self.scheduler.observe_outcome(dev_id, req, success=True)
                self._invoke_callback_safe(req)
    def get_io_status(self, request_id: str) -> Optional[Dict[str, Any]]:
        with self._state_lock:
            req = self.requests.get(request_id)
        if req is None:
            return None
        return {
            "request_id": req.request_id,
            "pid": req.pid,
            "device_id": req.device_id,
            "op_type": req.op_type,
            "size_kb": req.size_kb,
            "block_id": req.block_id,
            "priority": req.priority,
            "status": req.status,
            "is_prefetch": req.is_prefetch,
            "wait_ms": round(req.wait_ms, 2),
            "turnaround_ms": round(req.turnaround_ms, 2),
            "error_msg": req.error_msg,
        }
    def get_device_table(self) -> List[Dict[str, Any]]:
        with self._state_lock:
            runtimes = list(self.devices.values())
        rows: List[Dict[str, Any]] = []
        for rt in runtimes:
            with rt.lock:
                rows.append(rt.to_dict())
        return rows
    def get_recent_logs(self, limit: int = 20) -> List[Dict[str, Any]]:
        with self._state_lock:
            combined = list(self.completed_requests) + list(self.failed_requests)
        combined.sort(key=lambda r: r.finished_at or r.created_at, reverse=True)
        return [
            {
                "request_id": r.request_id,
                "pid": r.pid,
                "device_id": r.device_id,
                "op_type": r.op_type,
                "size_kb": r.size_kb,
                "status": r.status,
                "is_prefetch": r.is_prefetch,
                "wait_ms": round(r.wait_ms, 2),
                "turnaround_ms": round(r.turnaround_ms, 2),
                "error_msg": r.error_msg,
            }
            for r in combined[: max(1, int(limit))]
        ]
    def get_metrics_snapshot(self) -> Dict[str, Any]:
        elapsed = max(1e-6, time.monotonic() - self._start_time)
        with self._state_lock:
            done = list(self.completed_requests)
            failed = list(self.failed_requests)
        fg = [r for r in done if not r.is_prefetch]
        target = fg if fg else done
        count = len(target)
        avg_wait = sum(r.wait_ms for r in target) / count if count else 0.0
        avg_turn = sum(r.turnaround_ms for r in target) / count if count else 0.0
        return {
            "scheduler_mode": self.scheduler.mode,
            "completed_count": len(done),
            "foreground_completed_count": len(fg),
            "prefetch_completed_count": len(done) - len(fg),
            "failed_count": len(failed),
            "avg_wait_ms": round(avg_wait, 2),
            "avg_turnaround_ms": round(avg_turn, 2),
            "throughput_req_per_sec": round(count / elapsed, 2),
        }
    def shutdown(self, wait_timeout: float = 2.0) -> None:
        self._stop_event.set()
        with self._state_lock:
            wakes = list(self._wake_events.values())
            workers = list(self._workers.values())
        for w in wakes:
            w.set()
        for t in workers:
            if t.is_alive():
                t.join(timeout=wait_timeout)
