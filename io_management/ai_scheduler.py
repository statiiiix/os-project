from __future__ import annotations
import threading
import time
from collections import defaultdict
from typing import Dict, List, Optional, Tuple
from io_models import IORequest, VirtualDevice
class AIScheduler:
    """
    Adaptive I/O scheduler combining:
    - Online gradient-descent service-time estimation
    - Priority + anti-starvation aging dispatch scoring
    - Sequential read prefetch detection
    """
    def __init__(self, mode: str = "AI", learning_rate: float = 0.05) -> None:
        self.mode = mode.upper().strip()
        self.learning_rate = learning_rate
        self._lock = threading.Lock()
        # Feature weights: [bias, is_write, size_kb_norm, queue_depth_norm, block_seek_norm]
        # Initialized with reasonable domain priors so it works well from request #1.
        self._weights: Dict[str, List[float]] = defaultdict(
            lambda: [0.005, 0.004, 0.035, 0.002, 0.010]
        )
        # Tracks last read block per (pid, device_id) -> (last_block_id, step_delta)
        self._read_history: Dict[Tuple[int, str], Tuple[int, int]] = {}
        self._prefetched_blocks: Dict[Tuple[int, str], set[int]] = defaultdict(set)
    def set_mode(self, mode: str) -> None:
        normalized = mode.upper().strip()
        if normalized not in {"FCFS", "AI"}:
            raise ValueError(f"Unsupported scheduling mode: {mode}. Use 'FCFS' or 'AI'.")
        with self._lock:
            self.mode = normalized
    def get_mode(self) -> str:
        with self._lock:
            return self.mode
    def _block_seek_norm(self, req: IORequest, dev: Optional[VirtualDevice]) -> float:
        if req.block_id is None or dev is None or dev.last_block_id is None:
            return 0.25  # Neutral estimate when block locality is unknown
        distance = abs(req.block_id - dev.last_block_id)
        return min(distance / 500.0, 1.5)
    def _extract_features(
        self, req: IORequest, queue_depth: int, dev: Optional[VirtualDevice] = None
    ) -> List[float]:
        is_write = 1.0 if req.op_type == "WRITE" else 0.0
        size_norm = min(max(req.size_kb, 0) / 1024.0, 2.5)
        q_norm = min(max(queue_depth, 0) / 20.0, 2.5)
        seek_norm = self._block_seek_norm(req, dev)
        return [1.0, is_write, size_norm, q_norm, seek_norm]
    def predict_service_sec(
        self, req: IORequest, queue_depth: int, dev: Optional[VirtualDevice] = None
    ) -> float:
        x = self._extract_features(req, queue_depth, dev)
        with self._lock:
            w = list(self._weights[req.device_id])
        pred_sec = sum(wi * xi for wi, xi in zip(w, x))
        return max(0.001, pred_sec)
    def compute_score(
        self,
        req: IORequest,
        queue_depth: int,
        dev: Optional[VirtualDevice] = None,
        now: Optional[float] = None,
    ) -> float:
        """
        Lower score = higher dispatch priority (popped first from min-heap).
        In FCFS mode, arrival order (request_id) determines the score.
        """
        with self._lock:
            mode = self.mode
        if mode == "FCFS":
            return float(req.request_id)
        current_time = time.perf_counter() if now is None else now
        pred_service_sec = self.predict_service_sec(req, queue_depth, dev)
        wait_sec = max(0.0, current_time - req.arrival_time)
        # Shortest-expected-job + priority + aging bonus to prevent starvation
        aging_bonus = wait_sec * 0.30
        priority_term = req.priority * 0.12
        return (pred_service_sec * 12.0) + priority_term - aging_bonus
    def record_completion(
        self, req: IORequest, queue_depth_at_start: int, dev: Optional[VirtualDevice] = None
    ) -> None:
        """
        Online learning update after a request finishes executing.
        """
        if req.start_time is None or req.end_time is None:
            return
        actual_sec = max(0.001, req.end_time - req.start_time)
        x = self._extract_features(req, queue_depth_at_start, dev)
        with self._lock:
            w = self._weights[req.device_id]
            pred_sec = sum(wi * xi for wi, xi in zip(w, x))
            error = actual_sec - pred_sec
            # Gradient descent step with mild weight clamping for stability
            for i in range(len(w)):
                w[i] += self.learning_rate * error * x[i]
                w[i] = max(-0.5, min(2.0, w[i]))
    def suggest_prefetch_block(self, req: IORequest, queue_depth: int) -> Optional[int]:
        """
        Detects sequential READ patterns (e.g., block 10 -> 11 -> 12) and returns
        the next block_id to prefetch when the queue isn't heavily congested.
        """
        with self._lock:
            if self.mode != "AI":
                return None
            if req.op_type != "READ" or req.block_id is None or req.is_prefetch:
                return None
            if queue_depth > 3:
                return None
            key = (req.pid, req.device_id)
            prev = self._read_history.get(key)
            self._read_history[key] = (req.block_id, 0)
            if prev is None:
                return None
            prev_block, _ = prev
            stride = req.block_id - prev_block
            self._read_history[key] = (req.block_id, stride)
            # Sequential forward read with stride 1
            if stride == 1:
                next_block = req.block_id + 1
                if next_block not in self._prefetched_blocks[key]:
                    self._prefetched_blocks[key].add(next_block)
                    return next_block
        return None
    def get_model_state(self) -> Dict[str, object]:
        with self._lock:
            return {
                "mode": self.mode,
                "learning_rate": self.learning_rate,
                "weights_by_device": {k: [round(v, 5) for v in vals] for k, vals in self._weights.items()},
            }
add ai_scheduler.py
