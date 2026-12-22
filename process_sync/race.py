"""Scenario 1: race condition on a shared counter, without and with a mutex."""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Optional

from .monitor import EventLog, _record


@dataclass
class RaceResult:
    use_lock: bool
    threads: int
    increments: int
    expected: int
    actual: int
    elapsed: float

    @property
    def lost_updates(self) -> int:
        return self.expected - self.actual

    @property
    def consistent(self) -> bool:
        return self.lost_updates == 0

    def summary(self) -> str:
        mode = "WITH Lock" if self.use_lock else "WITHOUT Lock"
        status = "consistent" if self.consistent else "RACE CONDITION"
        return (f"[{mode}] {self.threads} threads x {self.increments} increments: "
                f"expected={self.expected}, actual={self.actual}, "
                f"lost updates={self.lost_updates} -> {status} "
                f"({self.elapsed * 1000:.1f} ms)")


def run_race_demo(threads: int = 4, increments: int = 1000, use_lock: bool = True,
                  log: Optional[EventLog] = None) -> RaceResult:
    """Several threads increment one shared counter.

    ``counter = counter + 1`` is really three steps: read, add, write. The
    ``time.sleep(0)`` between the read and the write makes the thread give up
    the CPU at that point, the way a timer interrupt can in a real OS. Without
    a lock, another thread then reads the same old value and one update is
    lost. With a lock, the read-modify-write is a critical section that only
    one thread can be in at a time.
    """
    if threads < 1 or increments < 0:
        raise ValueError("threads must be >= 1 and increments >= 0")

    shared = {"counter": 0}
    mutex = threading.Lock()
    start_line = threading.Barrier(threads)

    def increment() -> None:
        value = shared["counter"]        # read
        time.sleep(0)                    # context switch can happen here
        shared["counter"] = value + 1    # write

    def worker() -> None:
        start_line.wait()                # start all threads together
        _record(log, "start", "counter")
        for _ in range(increments):
            if use_lock:
                with mutex:              # enter critical section
                    increment()
            else:
                increment()
        _record(log, "done", "counter")

    workers = [threading.Thread(target=worker, name=f"T{i}") for i in range(threads)]
    t0 = time.perf_counter()
    for w in workers:
        w.start()
    for w in workers:
        w.join()
    elapsed = time.perf_counter() - t0

    result = RaceResult(use_lock, threads, increments, threads * increments,
                        shared["counter"], elapsed)
    _record(log, "result", "counter", f"expected={result.expected} actual={result.actual}")
    return result
