from __future__ import annotations
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple
from ai_scheduler import AIScheduler
from io_models import (
    DeviceState,
    DeviceType,
    IORequest,
    RequestStatus,
    VirtualDevice,
)
class IOManager:
    """
    Multithreaded I/O subsystem managing virtual devices, request queues,
    system-call-style submission, device faults, and AI-adaptive scheduling.
    """
    def __init__(
        self,
        scheduler: Optional[AIScheduler] = None,
        enable_prefetch: bool = True,
    ) -> None:
        self.scheduler = scheduler if scheduler is not None else AIScheduler(mode="AI")
        self.enable_prefetch = enable_prefetch
        self.devices: Dict[str, VirtualDevice] = {}
        self.requests: Dict[int, IORequest] = {}
        self.completed_requests: List[IORequest] = []
        self.failed_requests: List[IORequest] = []
        self._req_counter: int = 0
        self._state_lock = threading.Lock()
        self._start_time: float = time.perf_counter()
    def _next_request_id_locked(self) -> int:
        self._req_counter += 1
        return self._req_counter
    def register_device(
        self,
        device_id: str,
        device_type: DeviceType | str,
        base_latency_sec: float = 0.005,
        kb_per_sec: float = 10000.0,
        write_multiplier: float = 1.35,
    ) -> VirtualDevice:
        """Registers a virtual I/O device and starts its dedicated worker thread."""
        dtype = device_type if isinstance(device_type, DeviceType) else DeviceType(device_type.upper().strip())
        with self._state_lock:
            if device_id in self.devices:
                raise ValueError(f"Device '{device_id}' is already registered.")
            dev = VirtualDevice(
                device_id=device_id,
                device_type=dtype,
                base_latency_sec=base_latency_sec,
                kb_per_sec=kb_per_sec,
                write_multiplier=write_multiplier,
            )
            worker = threading.Thread(
                target=self._device_worker,
                args=(dev,),
                name=f"IO-Worker-{device_id}",
                daemon=True,
            )
            dev.worker_thread = worker
            self.devices[device_id] = dev
        worker.start()
        return dev
    def set_device_fault(self, device_id: str, is_faulty: bool) -> None:
        """Simulates or clears a hardware error state on a virtual device."""
        with self._state_lock:
            dev = self.devices.get(device_id)
        if dev is None:
            raise ValueError(f"Unknown device '{device_id}'.")
        with dev.cond:
            if is_faulty:
                dev.state = DeviceState.ERROR
            else:
                dev.state = DeviceState.BUSY if dev.active_request is not None else DeviceState.IDLE
            dev.cond.notify_all()
    def _enqueue_request(
        self,
        dev: VirtualDevice,
        pid: int,
        op_type: str,
        size_kb: int,
        priority: int,
        block_id: Optional[int],
        is_prefetch: bool,
        callback: Optional[Callable[[IORequest], None]],
    ) -> IORequest:
        with self._state_lock:
            req_id = self._next_request_id_locked()
            req = IORequest(
                request_id=req_id,
                pid=pid,
                device_id=dev.device_id,
                op_type=op_type,
                size_kb=size_kb,
                priority=priority,
                block_id=block_id,
                is_prefetch=is_prefetch,
                callback=callback,
            )
            self.requests[req_id] = req
        with dev.cond:
            if dev.state == DeviceState.ERROR:
                req.mark_failed(f"Device '{dev.device_id}' is in ERROR state.")
                with self._state_lock:
                    dev.failed_count += 1
                    self.failed_requests.append(req)
                return req
            q_depth = dev.queue_length_locked()
            score = self.scheduler.compute_score(req, q_depth, dev=dev, now=req.arrival_time)
            dev.enqueue_locked(score, req)
            dev.cond.notify()
        return req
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
        """
        System-call-style entry point to submit an I/O request.
        - Validates device and arguments.
        - Optionally triggers a speculative read-prefetch when AI mode is active.
        - Blocks until completion if blocking=True, or returns immediately if blocking=False.
        """
        if size_kb <= 0:
            raise ValueError("size_kb must be a positive integer.")
        if not (1 <= priority <= 10):
            raise ValueError("priority must be between 1 (highest) and 10 (lowest).")

        with self._state_lock:
            dev = self.devices.get(device_id)
        if dev is None:
            raise ValueError(f"Unknown device '{device_id}'.")
        req = self._enqueue_request(
            dev=dev,
            pid=pid,
            op_type=op_type,
            size_kb=size_kb,
            priority=priority,
            block_id=block_id,
            is_prefetch=False,
            callback=callback,
        )
        # Optional AI read-prefetch hint on sequential reads
        if self.enable_prefetch and req.status == RequestStatus.QUEUED:
            with dev.cond:
                q_len = dev.queue_length_locked()
            prefetch_block = self.scheduler.suggest_prefetch_block(req, q_len)
            if prefetch_block is not None:
                self._enqueue_request(
                    dev=dev,
                    pid=pid,
                    op_type="READ",
                    size_kb=size_kb,
                    priority=min(10, priority + 3),  # Lower priority than foreground requests
                    block_id=prefetch_block,
                    is_prefetch=True,
                    callback=None,
                )
        if blocking:
            req.done_event.wait(timeout=timeout)
        return req
    def _simulate_io_duration_sec(self, dev: VirtualDevice, req: IORequest) -> float:
        seek_factor = 1.0
        if req.block_id is not None and dev.last_block_id is not None:
            seek_distance = abs(req.block_id - dev.last_block_id)
            seek_factor = 1.0 + min(seek_distance / 1000.0, 0.5)
        op_factor = dev.write_multiplier if req.op_type == "WRITE" else 1.0
        transfer_sec = req.size_kb / max(dev.kb_per_sec, 1.0)
        return (dev.base_latency_sec + transfer_sec) * op_factor * seek_factor
    def _device_worker(self, dev: VirtualDevice) -> None:
        """Dedicated worker loop per virtual device."""
        while True:
            with dev.cond:
                while dev.running and (not dev.queue or dev.state == DeviceState.ERROR):
                    dev.cond.wait(timeout=0.1)
                if not dev.running and not dev.queue:
                    break
                # Re-score queued items in AI mode so aging prevents starvation
                if self.scheduler.get_mode() == "AI" and len(dev.queue) > 1:
                    now = time.perf_counter()
                    q_depth = dev.queue_length_locked()
                    rescored: List[Tuple[float, int, IORequest]] = [
                        (self.scheduler.compute_score(r, q_depth, dev=dev, now=now), r_id, r)
                        for _, r_id, r in dev.queue
                    ]
                    dev.replace_queue_locked(rescored)
                req = dev.dequeue_locked()
                if req is None:
                    continue
                q_depth_at_dispatch = dev.queue_length_locked()
                dev.state = DeviceState.BUSY
                dev.active_request = req
            req.mark_started()
            duration_sec = self._simulate_io_duration_sec(dev, req)
            time.sleep(duration_sec)
            end_ts = time.perf_counter()
            # Check if device faulted while request was executing
            with dev.cond:
                faulted = dev.state == DeviceState.ERROR
                if not faulted:
                    if req.block_id is not None:
                        dev.last_block_id = req.block_id
                    dev.completed_count += 1
                    dev.total_busy_sec += max(0.0, end_ts - (req.start_time or end_ts))
                else:
                    dev.failed_count += 1
                dev.active_request = None
                if dev.state != DeviceState.ERROR:
                    dev.state = DeviceState.IDLE
                dev.cond.notify_all()
            if faulted:
                req.mark_failed(f"Device '{dev.device_id}' encountered a fault during I/O.", now=end_ts)
                with self._state_lock:
                    self.failed_requests.append(req)
                continue
            req.mark_completed(now=end_ts)
            self.scheduler.record_completion(req, q_depth_at_dispatch, dev=dev)
            with self._state_lock:
                self.completed_requests.append(req)
    def get_io_status(self, request_id: int) -> Optional[Dict[str, Any]]:
        with self._state_lock:
            req = self.requests.get(request_id)
        return req.to_dict() if req is not None else None
    def get_device_table(self) -> List[Dict[str, Any]]:
        elapsed = time.perf_counter() - self._start_time
        with self._state_lock:
            devs = list(self.devices.values())
        return [d.to_status_dict(elapsed) for d in devs]
    def get_recent_logs(self, limit: int = 20) -> List[Dict[str, Any]]:
        with self._state_lock:
            combined = list(self.completed_requests) + list(self.failed_requests)
        combined.sort(key=lambda r: r.end_time or r.arrival_time, reverse=True)
        return [r.to_dict() for r in combined[:limit]]
    def get_metrics_snapshot(self) -> Dict[str, Any]:
        elapsed = max(1e-6, time.perf_counter() - self._start_time)
        with self._state_lock:
            done = list(self.completed_requests)
            failed = list(self.failed_requests)
        foreground_done = [r for r in done if not r.is_prefetch]
        target = foreground_done if foreground_done else done
        count = len(target)
        avg_wait = sum(r.wait_time_ms for r in target) / count if count else 0.0
        avg_service = sum(r.service_time_ms for r in target) / count if count else 0.0
        avg_turnaround = sum(r.turnaround_time_ms for r in target) / count if count else 0.0
        throughput_rps = count / elapsed
        return {
            "scheduler_mode": self.scheduler.get_mode(),
            "completed_count": len(done),
            "foreground_completed_count": len(foreground_done),
            "prefetch_completed_count": len(done) - len(foreground_done),
            "failed_count": len(failed),
            "avg_wait_ms": round(avg_wait, 2),
            "avg_service_ms": round(avg_service, 2),
            "avg_turnaround_ms": round(avg_turnaround, 2),
            "throughput_req_per_sec": round(throughput_rps, 2),
        }
    def shutdown(self, wait_timeout: float = 2.0) -> None:
        """Stops all device worker threads cleanly."""
        with self._state_lock:
            devs = list(self.devices.values())
        for dev in devs:
            with dev.cond:
                dev.running = False
                dev.cond.notify_all()
        for dev in devs:
            if dev.worker_thread is not None and dev.worker_thread.is_alive():
                dev.worker_thread.join(timeout=wait_timeout)
add io_manager.py
