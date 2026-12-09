from __future__ import annotations
import random
import threading
import time
from dataclasses import dataclass
from typing import Dict, List, Optional
from ai_scheduler import AIScheduler
from io_manager import IOManager
from io_models import DeviceType
@dataclass(frozen=True)
class WorkloadItem:
    pid: int
    device_id: str
    op_type: str
    size_kb: int
    priority: int
    block_id: Optional[int]
    pre_submit_sleep_sec: float
def build_mixed_burst_workload(seed: int = 42) -> List[WorkloadItem]:
    """
    Simulates concurrent processes submitting large writes alongside
    smaller/higher-priority reads—a classic scenario where FCFS causes convoy delays.
    """
    rng = random.Random(seed)
    items: List[WorkloadItem] = []
    pids = [10, 11, 12, 13, 14, 15]
    for idx in range(28):
        pid = rng.choice(pids)
        if idx % 4 == 0:
            # Heavy write burst
            items.append(
                WorkloadItem(
                    pid=pid,
                    device_id="disk0",
                    op_type="WRITE",
                    size_kb=rng.randint(512, 1536),
                    priority=rng.randint(5, 9),
                    block_id=rng.randint(0, 400),
                    pre_submit_sleep_sec=0.001,
                )
            )
        elif idx % 5 == 0:
            # Network transfer
            items.append(
                WorkloadItem(
                    pid=pid,
                    device_id="net0",
                    op_type="READ" if idx % 2 == 0 else "WRITE",
                    size_kb=rng.randint(32, 512),
                    priority=rng.randint(2, 7),
                    block_id=None,
                    pre_submit_sleep_sec=0.001,
                )
            )
        else:
            # Interactive / urgent smaller disk read
            items.append(
                WorkloadItem(
                    pid=pid,
                    device_id="disk0",
                    op_type="READ",
                    size_kb=rng.randint(8, 64),
                    priority=rng.randint(1, 5),
                    block_id=rng.randint(0, 400),
                    pre_submit_sleep_sec=0.001,
                )
            )
    return items
def build_sequential_read_workload() -> List[WorkloadItem]:
    """
    Simulates sequential block reads (100, 101, 102...) so AI prefetching
    and locality scoring can be observed.
    """
    items: List[WorkloadItem] = []
    for step in range(16):
        items.append(
            WorkloadItem(
                pid=20,
                device_id="disk0",
                op_type="READ",
                size_kb=64,
                priority=3,
                block_id=100 + step,
                pre_submit_sleep_sec=0.003,
            )
        )
    return items
def _create_manager(mode: str, enable_prefetch: bool) -> IOManager:
    scheduler = AIScheduler(mode=mode, learning_rate=0.06)
    mgr = IOManager(scheduler=scheduler, enable_prefetch=enable_prefetch)
    mgr.register_device(
        device_id="disk0",
        device_type=DeviceType.DISK,
        base_latency_sec=0.004,
        kb_per_sec=14000.0,
        write_multiplier=1.40,
    )
    mgr.register_device(
        device_id="net0",
        device_type=DeviceType.NET,
        base_latency_sec=0.002,
        kb_per_sec=25000.0,
        write_multiplier=1.15,
    )
    return mgr
def run_scenario(
    scenario_name: str,
    mode: str,
    workload: List[WorkloadItem],
    enable_prefetch: bool = True,
    inject_fault_midway: bool = False,
) -> Dict[str, object]:
    mgr = _create_manager(mode=mode, enable_prefetch=enable_prefetch)
    caller_threads: List[threading.Thread] = []

    def _submit_one(item: WorkloadItem) -> None:
        mgr.submit_io(
            pid=item.pid,
            device_id=item.device_id,
            op_type=item.op_type,
            size_kb=item.size_kb,
            priority=item.priority,
            block_id=item.block_id,
            blocking=True,
        )
    start_wall = time.perf_counter()
    for i, item in enumerate(workload):
        if item.pre_submit_sleep_sec > 0:
            time.sleep(item.pre_submit_sleep_sec)
        if inject_fault_midway and i == len(workload) // 2:
            # Briefly fault net0 and recover it to test fault resilience
            mgr.set_device_fault("net0", True)
            time.sleep(0.015)
            mgr.set_device_fault("net0", False)
        t = threading.Thread(target=_submit_one, args=(item,), daemon=True)
        t.start()
        caller_threads.append(t)
    for t in caller_threads:
        t.join()
    # Give any background prefetch requests a brief moment to settle
    time.sleep(0.03)
    elapsed_wall = max(1e-6, time.perf_counter() - start_wall)
    metrics = mgr.get_metrics_snapshot()
    devices = mgr.get_device_table()
    recent_logs = mgr.get_recent_logs(limit=6)
    model_state = mgr.scheduler.get_model_state()
    mgr.shutdown()
    return {
        "scenario": scenario_name,
        "mode": mode,
        "wall_time_sec": round(elapsed_wall, 3),
        "metrics": metrics,
        "devices": devices,
        "recent_logs": recent_logs,
        "model_state": model_state,
    }
def _pct_delta(baseline: float, ai_val: float, lower_is_better: bool = True) -> str:
    if baseline <= 0:
        return "n/a"
    diff_pct = ((ai_val - baseline) / baseline) * 100.0
    if lower_is_better:
        # Negative diff_pct means lower latency (improvement)
        improvement = -diff_pct
        sign = "+" if improvement >= 0 else ""
        return f"{sign}{improvement:.1f}% faster"
    else:
        sign = "+" if diff_pct >= 0 else ""
        return f"{sign}{diff_pct:.1f}%"
def print_comparison(scenario_name: str, fcfs_res: Dict[str, object], ai_res: Dict[str, object]) -> None:
    fm = fcfs_res["metrics"]  # type: ignore[index]
    am = ai_res["metrics"]    # type: ignore[index]
    print(f"\n=== Scenario: {scenario_name} ===")
    print(f"{'Metric':<24} {'FCFS':<16} {'AI-Adaptive':<16} {'Delta'}")
    print("-" * 76)
    print(
        f"{'Avg Wait (ms)':<24} {fm['avg_wait_ms']:<16} {am['avg_wait_ms']:<16} "
        f"{_pct_delta(fm['avg_wait_ms'], am['avg_wait_ms'], lower_is_better=True)}"
    )
    print(
        f"{'Avg Turnaround (ms)':<24} {fm['avg_turnaround_ms']:<16} {am['avg_turnaround_ms']:<16} "
        f"{_pct_delta(fm['avg_turnaround_ms'], am['avg_turnaround_ms'], lower_is_better=True)}"
    )
    print(
        f"{'Throughput (req/s)':<24} {fm['throughput_req_per_sec']:<16} {am['throughput_req_per_sec']:<16} "
        f"{_pct_delta(fm['throughput_req_per_sec'], am['throughput_req_per_sec'], lower_is_better=False)}"
    )
    print(
        f"{'Prefetch Completed':<24} {fm['prefetch_completed_count']:<16} {am['prefetch_completed_count']:<16} -"
    )
    print(
        f"{'Failed Requests':<24} {fm['failed_count']:<16} {am['failed_count']:<16} -"
    )
if __name__ == "__main__":
    mixed_wl = build_mixed_burst_workload(seed=42)
    fcfs_mixed = run_scenario("Mixed Burst + Fault Test", "FCFS", mixed_wl, enable_prefetch=False, inject_fault_midway=True)
    ai_mixed = run_scenario("Mixed Burst + Fault Test", "AI", mixed_wl, enable_prefetch=True, inject_fault_midway=True)
    print_comparison("Mixed Burst + Fault Test", fcfs_mixed, ai_mixed)
    seq_wl = build_sequential_read_workload()
    fcfs_seq = run_scenario("Sequential Read Stream", "FCFS", seq_wl, enable_prefetch=False)
    ai_seq = run_scenario("Sequential Read Stream", "AI", seq_wl, enable_prefetch=True)
    print_comparison("Sequential Read Stream", fcfs_seq, ai_seq)
    print("\nLearned AI Weights (disk0):", ai_mixed["model_state"]["weights_by_device"].get("disk0"))  # type: ignore[index]
    print("Sample AI Device Table:", ai_mixed["devices"])
add benchmark_io.py
