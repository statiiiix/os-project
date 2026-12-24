from __future__ import annotations
from typing import Dict, List, Optional
from .io_models import IORequest
class AIScheduler:
    """
    Supports FCFS, SSTF (seek/locality-aware), and AI (adaptive linear scoring)
    per device so admins can compare policies live.
    """
    VALID_MODES = ("FCFS", "SSTF", "AI")
    def __init__(self, mode: str = "AI", learning_rate: float = 0.06) -> None:
        normalized = (mode or "AI").upper()
        self.mode = normalized if normalized in self.VALID_MODES else "AI"
        self.learning_rate = float(learning_rate)
        # [queue_pressure, priority_weight, locality_weight, size_penalty, age_bonus]
        self._weights_by_device: Dict[str, List[float]] = {}
    def ensure_device(self, device_id: str) -> List[float]:
        if device_id not in self._weights_by_device:
            self._weights_by_device[device_id] = [0.02, 0.03, 0.05, 0.2, 0.02]
        return self._weights_by_device[device_id]
    def select_next_index(
        self,
        device_id: str,
        queue: List[IORequest],
        last_block_id: Optional[int],
        policy_override: Optional[str] = None,
    ) -> int:
        if not queue:
            return -1
        policy = (policy_override or self.mode).upper()
        if policy == "FCFS":
            return 0
        if policy == "SSTF":
            return self._select_sstf(queue, last_block_id)
        return self._select_ai(device_id, queue, last_block_id)
    def _select_sstf(self, queue: List[IORequest], last_block_id: Optional[int]) -> int:
        if last_block_id is None:
            return 0
        best_idx = 0
        best_dist = float("inf")
        for idx, req in enumerate(queue):
            if req.block_id is None:
                dist = 10_000.0
            else:
                dist = float(abs(req.block_id - last_block_id))
            if dist < best_dist:
                best_dist = dist
                best_idx = idx
        return best_idx
    def _select_ai(
        self,
        device_id: str,
        queue: List[IORequest],
        last_block_id: Optional[int],
    ) -> int:
        weights = self.ensure_device(device_id)
        q_len = float(len(queue))
        best_idx = 0
        best_score = float("-inf")
        for idx, req in enumerate(queue):
            prio_term = max(0.0, (10 - req.priority) / 10.0)
            if req.block_id is not None and last_block_id is not None:
                locality_term = 1.0 / (1.0 + abs(req.block_id - last_block_id) / 16.0)
            else:
                locality_term = 0.25
            size_term = min(1.0, req.size_kb / 1024.0)
            age_term = min(5.0, req.wait_ms / 100.0)
            score = (
                weights[0] * q_len
                + weights[1] * prio_term * 10.0
                + weights[2] * locality_term * 10.0
                - weights[3] * size_term * 5.0
                + weights[4] * age_term
            )
            if score > best_score:
                best_score = score
                best_idx = idx
        return best_idx
    def observe_outcome(self, device_id: str, req: IORequest, success: bool) -> None:
        weights = self.ensure_device(device_id)
        reward = 1.0 if success else -1.0
        step = self.learning_rate * reward * 0.05
        weights[2] = max(
            0.0, min(1.0, weights[2] + (step if req.block_id is not None else -step * 0.2))
        )
        weights[4] = max(
            0.0, min(1.0, weights[4] + (step * 0.5 if req.wait_ms > 150 else 0.0))
        )
    def get_model_state(self) -> Dict[str, object]:
        return {
            "mode": self.mode,
            "learning_rate": self.learning_rate,
            "weights_by_device": {
                k: [round(v, 5) for v in vals] for k, vals in self._weights_by_device.items()
            },
        }
