# I/O Management & AI Adaptive Scheduler

This module implements the **I/O Management** service for our team's Python Operating System simulation project, using multithreading to manage concurrent I/O requests across virtual devices and integrating a lightweight **AI module** to improve scheduling performance and read locality[cite: 1, 2, 3].

## Module Structure

* `__init__.py` — Package initialization and exports.
* `io_models.py` — Defines `DeviceType`, `DeviceState`, `RequestStatus`, `IORequest` (with timing properties, completion events, and callbacks), and `VirtualDevice` (with min-heap queue operations and device state/utilization tracking).
* `ai_scheduler.py` — Implements `AIScheduler` with `FCFS` and `AI` modes, online service-time prediction, priority + anti-starvation aging dispatch scoring, and sequential read prefetch suggestions[cite: 1, 2, 3].
* `io_manager.py` — Implements `IOManager` with per-device worker threads, condition-variable synchronization, blocking/non-blocking `submit_io`, device fault simulation/recovery, and telemetry/metrics helpers[cite: 1, 2, 3].
* `benchmark_io.py` — Runs repeatable `FCFS` vs. `AI` benchmarks across mixed burst workloads, sequential read streams, and simulated device faults.

## AI Performance Enhancements

To improve I/O performance over standard FIFO/FCFS queueing, `AIScheduler` provides:
* **Online Service-Time Estimation:** Tracks features such as operation type (`READ` vs. `WRITE`), transfer size (`size_kb`), queue depth, and block seek distance, updating weights online as requests complete.
* **Adaptive Dispatch Scoring with Anti-Starvation:** Prioritizes shorter/higher-priority requests while adding an aging bonus based on wait time so queued requests do not starve.
* **Sequential Read Prefetching:** Detects sequential block reads (`block_id`, `block_id + 1`, ...) per `(pid, device_id)` and can queue low-priority read-ahead requests when `AI` mode and prefetching are enabled.

## Team Integration Interface

Other modules in the OS simulation can interact with `IOManager` through these methods:

| Method | Purpose | Used By |
| :--- | :--- | :--- |
| `register_device(...)` | Registers a virtual device (`DISK`, `NET`, `PRINTER`, `CONSOLE`) and starts its worker thread. | Kernel / Setup / CLI |
| `submit_io(...)` | Submits an I/O request (`blocking=True` or `blocking=False`) and returns the `IORequest`. | CPU Scheduler, File/Net Modules, CLI/GUI |
| `set_device_fault(device_id, is_faulty)` | Toggles a device between fault (`ERROR`) and normal operation. | Error Detection & Handling |
| `get_io_status(request_id)` | Returns status and timing details for a specific request. | CLI/GUI, Calling Processes |
| `get_device_table()` | Returns current state, queue length, active request, and utilization per device. | CLI/GUI, Accounting |
| `get_recent_logs(limit=20)` | Returns recent completed/failed I/O request records. | CLI/GUI, Accounting |
| `get_metrics_snapshot()` | Returns average wait time, service time, turnaround time, and throughput. | Accounting, Benchmarking |

## Running the Benchmark

From the repository root:

```bash
python3 -m io_management.benchmark_io
```

## Using it in the team console

`io_service.py` (repository root) registers the I/O commands with the console:

```bash
python3 -m gui cli --services io_service
```
