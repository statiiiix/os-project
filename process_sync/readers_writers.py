"""Scenario 3: Readers-Writers.

Many readers may read at the same time, but a writer needs exclusive access.
The lock below prefers writers: once a writer is waiting, new readers queue
behind it, so a steady stream of readers cannot starve the writers.
"""
from __future__ import annotations

import random
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Iterator, Optional

from .monitor import EventLog, _record


class ReadWriteLock:
    def __init__(self) -> None:
        self._cond = threading.Condition(threading.Lock())
        self._readers = 0
        self._writer = False
        self._waiting_writers = 0

    def acquire_read(self) -> None:
        with self._cond:
            while self._writer or self._waiting_writers > 0:
                self._cond.wait()
            self._readers += 1

    def release_read(self) -> None:
        with self._cond:
            self._readers -= 1
            if self._readers == 0:
                self._cond.notify_all()

    def acquire_write(self) -> None:
        with self._cond:
            self._waiting_writers += 1
            try:
                while self._writer or self._readers > 0:
                    self._cond.wait()
            finally:
                self._waiting_writers -= 1
            self._writer = True

    def release_write(self) -> None:
        with self._cond:
            self._writer = False
            self._cond.notify_all()

    @contextmanager
    def read_locked(self) -> Iterator[None]:
        self.acquire_read()
        try:
            yield
        finally:
            self.release_read()

    @contextmanager
    def write_locked(self) -> Iterator[None]:
        self.acquire_write()
        try:
            yield
        finally:
            self.release_write()


class _NoLock:
    """Stand-in used when use_lock=False, to show what goes wrong."""

    @contextmanager
    def read_locked(self) -> Iterator[None]:
        yield

    @contextmanager
    def write_locked(self) -> Iterator[None]:
        yield


@dataclass
class ReadersWritersResult:
    use_lock: bool
    readers: int
    writers: int
    reads: int
    writes: int
    max_concurrent_readers: int
    exclusion_violations: int   # a writer overlapped with anyone else
    inconsistent_reads: int     # a reader saw a half-finished write
    elapsed: float

    @property
    def consistent(self) -> bool:
        return self.exclusion_violations == 0 and self.inconsistent_reads == 0

    def summary(self) -> str:
        mode = "WITH RW-lock" if self.use_lock else "WITHOUT lock"
        status = "consistent" if self.consistent else "INCONSISTENT"
        return (f"[{mode}] {self.readers} readers / {self.writers} writers: "
                f"reads={self.reads}, writes={self.writes}, "
                f"max concurrent readers={self.max_concurrent_readers}, "
                f"exclusion violations={self.exclusion_violations}, "
                f"inconsistent reads={self.inconsistent_reads} -> {status} "
                f"({self.elapsed * 1000:.1f} ms)")


def run_readers_writers(readers: int = 4, writers: int = 2, ops_per_thread: int = 10,
                        read_time: float = 0.002, write_time: float = 0.003,
                        use_lock: bool = True, seed: Optional[int] = None,
                        log: Optional[EventLog] = None) -> ReadersWritersResult:
    """Writers update a two-field record (a, b) and always keep a == b.
    A reader that sees a != b read a half-written record."""
    rng = random.Random(seed)
    jitter = [rng.uniform(0, 0.002) for _ in range(readers + writers)]

    lock = ReadWriteLock() if use_lock else _NoLock()
    record = {"a": 0, "b": 0}
    stats_lock = threading.Lock()
    stats = {"active_readers": 0, "active_writers": 0, "max_readers": 0,
             "violations": 0, "inconsistent": 0, "reads": 0, "writes": 0}

    def reader(idx: int) -> None:
        for _ in range(ops_per_thread):
            time.sleep(jitter[idx])
            with lock.read_locked():
                with stats_lock:
                    stats["active_readers"] += 1
                    stats["max_readers"] = max(stats["max_readers"], stats["active_readers"])
                    if stats["active_writers"] > 0:
                        stats["violations"] += 1
                _record(log, "read-start", "record")
                a = record["a"]
                time.sleep(read_time)
                b = record["b"]
                with stats_lock:
                    stats["active_readers"] -= 1
                    stats["reads"] += 1
                    if a != b:
                        stats["inconsistent"] += 1
                _record(log, "read-end", "record", f"a={a} b={b}")

    def writer(idx: int) -> None:
        for _ in range(ops_per_thread):
            time.sleep(jitter[readers + idx])
            with lock.write_locked():
                with stats_lock:
                    stats["active_writers"] += 1
                    if stats["active_writers"] > 1 or stats["active_readers"] > 0:
                        stats["violations"] += 1
                _record(log, "write-start", "record")
                value = record["a"] + 1
                record["a"] = value
                time.sleep(write_time)      # record is half-written here
                record["b"] = value
                with stats_lock:
                    stats["active_writers"] -= 1
                    stats["writes"] += 1
                _record(log, "write-end", "record", f"value={value}")

    threads = ([threading.Thread(target=reader, args=(i,), name=f"Reader{i}") for i in range(readers)]
               + [threading.Thread(target=writer, args=(i,), name=f"Writer{i}") for i in range(writers)])
    t0 = time.perf_counter()
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    elapsed = time.perf_counter() - t0

    return ReadersWritersResult(use_lock, readers, writers, stats["reads"], stats["writes"],
                                stats["max_readers"], stats["violations"],
                                stats["inconsistent"], elapsed)
