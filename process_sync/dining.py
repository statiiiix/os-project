"""Scenario 4: Dining Philosophers - deadlock, detection and prevention.

Strategies:
  naive   - pick up left fork, then right. All four Coffman conditions can hold,
            so it can DEADLOCK (everyone holds a left fork, waits for a right one).
  ordered - resource ordering: always pick up the lower-numbered fork first.
            Breaks "circular wait", so deadlock is impossible.
  waiter  - a counting semaphore lets at most N-1 philosophers try to eat at
            once. Breaks circular wait too: at least one can always get both forks.

A watchdog thread checks the wait-for graph. When it finds a cycle it reports
the deadlock and recovers by telling every philosopher to give up its forks.
"""
from __future__ import annotations

import random
import threading
import time
from dataclasses import dataclass, field
from typing import Optional

from .monitor import EventLog, WaitForGraph, _record

STRATEGIES = ("naive", "ordered", "waiter")


@dataclass
class DiningResult:
    strategy: str
    philosophers: int
    meals_target: int
    meals_eaten: list[int]
    deadlocked: bool
    deadlock_cycle: str
    timed_out: bool
    avg_wait: float
    max_wait: float
    elapsed: float
    params: dict = field(default_factory=dict)

    @property
    def completed(self) -> bool:
        return all(m == self.meals_target for m in self.meals_eaten)

    def summary(self) -> str:
        if self.deadlocked:
            status = f"DEADLOCK detected and recovered: {self.deadlock_cycle}"
        elif self.timed_out:
            status = "TIMED OUT (no deadlock cycle, possible starvation)"
        else:
            status = "all philosophers finished, no deadlock"
        return (f"[{self.strategy}] {self.philosophers} philosophers x {self.meals_target} meals: "
                f"meals eaten={self.meals_eaten}, avg wait for forks={self.avg_wait * 1000:.1f} ms, "
                f"max wait={self.max_wait * 1000:.1f} ms ({self.elapsed * 1000:.1f} ms)\n  -> {status}")


def run_dining_philosophers(philosophers: int = 5, meals: int = 3, strategy: str = "ordered",
                            think_time: float = 0.01, eat_time: float = 0.01,
                            grab_delay: float = 0.0, time_limit: float = 5.0,
                            seed: Optional[int] = None,
                            log: Optional[EventLog] = None) -> DiningResult:
    """``grab_delay`` is how long a philosopher holds the first fork before
    reaching for the second: the hold-and-wait window. The longer it is, the
    more likely the naive strategy deadlocks."""
    if strategy not in STRATEGIES:
        raise ValueError(f"strategy must be one of {STRATEGIES}")
    if philosophers < 2:
        raise ValueError("need at least 2 philosophers")

    rng = random.Random(seed)
    think_plan = [[rng.uniform(0, think_time) for _ in range(meals)] for _ in range(philosophers)]

    forks = [threading.Lock() for _ in range(philosophers)]
    graph = WaitForGraph()
    stop = threading.Event()
    waiter = threading.Semaphore(philosophers - 1)
    meals_eaten = [0] * philosophers
    waits: list[float] = []
    stats_lock = threading.Lock()
    deadlock_info = {"cycle": None}

    def take_fork(name: str, idx: int) -> bool:
        resource = f"fork{idx}"
        graph.waiting(name, resource)
        _record(log, "wait", resource)
        while not stop.is_set():
            if forks[idx].acquire(timeout=0.02):
                graph.acquired(name, resource)
                _record(log, "acquire", resource)
                return True
        graph.stop_waiting(name)
        return False

    def put_fork(name: str, idx: int) -> None:
        graph.released(name, f"fork{idx}")       # update graph BEFORE releasing
        forks[idx].release()
        _record(log, "release", f"fork{idx}")

    def philosopher(i: int) -> None:
        name = threading.current_thread().name
        left, right = i, (i + 1) % philosophers
        first, second = (min(left, right), max(left, right)) if strategy == "ordered" else (left, right)

        for meal in range(meals):
            if stop.is_set():
                return
            time.sleep(think_plan[i][meal])               # think
            if strategy == "waiter":
                while not waiter.acquire(timeout=0.02):
                    if stop.is_set():
                        return
            held: list[int] = []
            t0 = time.perf_counter()
            try:
                if not take_fork(name, first):
                    return
                held.append(first)
                if grab_delay:
                    time.sleep(grab_delay)                # hold-and-wait window
                if not take_fork(name, second):
                    return
                held.append(second)
                with stats_lock:
                    waits.append(time.perf_counter() - t0)
                _record(log, "eat", detail=f"meal {meal + 1}")
                time.sleep(eat_time)
                meals_eaten[i] += 1
            finally:
                for idx in reversed(held):
                    put_fork(name, idx)
                if strategy == "waiter":
                    waiter.release()

    def watchdog(workers: list[threading.Thread], deadline: float) -> None:
        suspect = None
        while any(w.is_alive() for w in workers):
            if time.perf_counter() > deadline:
                stop.set()
                return
            cycle = graph.find_cycle()
            # require the same cycle on two checks in a row before declaring deadlock
            if cycle is not None and cycle == suspect:
                deadlock_info["cycle"] = WaitForGraph.describe(cycle)
                _record(log, "deadlock", detail=deadlock_info["cycle"])
                stop.set()                                # recovery: everyone backs off
                return
            suspect = cycle
            time.sleep(0.03)

    workers = [threading.Thread(target=philosopher, args=(i,), name=f"P{i}")
               for i in range(philosophers)]
    t0 = time.perf_counter()
    for w in workers:
        w.start()
    dog = threading.Thread(target=watchdog, args=(workers, t0 + time_limit), name="Watchdog")
    dog.start()
    for w in workers:
        w.join()
    dog.join()
    elapsed = time.perf_counter() - t0

    deadlocked = deadlock_info["cycle"] is not None
    return DiningResult(
        strategy=strategy, philosophers=philosophers, meals_target=meals,
        meals_eaten=meals_eaten, deadlocked=deadlocked,
        deadlock_cycle=deadlock_info["cycle"] or "",
        timed_out=stop.is_set() and not deadlocked,
        avg_wait=sum(waits) / len(waits) if waits else 0.0,
        max_wait=max(waits) if waits else 0.0,
        elapsed=elapsed,
        params=dict(philosophers=philosophers, meals=meals, think_time=think_time,
                    eat_time=eat_time, grab_delay=grab_delay),
    )
