"""Scenario 2: Producer-Consumer (bounded buffer) using two counting semaphores
and a mutex, the classic textbook solution:

    empty = Semaphore(N)   # free slots
    full  = Semaphore(0)   # filled slots
    mutex = Lock()         # protects the buffer itself
"""
from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Optional

from .monitor import EventLog, _record

_STOP = object()  # sentinel ("poison pill") that tells a consumer to exit


class BoundedBuffer:
    def __init__(self, capacity: int, log: Optional[EventLog] = None):
        if capacity < 1:
            raise ValueError("capacity must be >= 1")
        self.capacity = capacity
        self._items: deque = deque()
        self._mutex = threading.Lock()
        self._empty = threading.Semaphore(capacity)
        self._full = threading.Semaphore(0)
        self._log = log
        self.max_occupancy = 0

    def put(self, item: Any, timeout: Optional[float] = None) -> float:
        """Insert an item, blocking while the buffer is full. Returns seconds waited."""
        t0 = time.perf_counter()
        if not self._empty.acquire(blocking=True, timeout=timeout):  # wait(empty)
            raise TimeoutError("buffer full")
        waited = time.perf_counter() - t0
        with self._mutex:                                             # wait(mutex)
            self._items.append(item)
            self.max_occupancy = max(self.max_occupancy, len(self._items))
            size = len(self._items)
        self._full.release()                                          # signal(full)
        if item is not _STOP:
            _record(self._log, "produce", "buffer", f"{item} size={size}/{self.capacity}")
        return waited

    def get(self, timeout: Optional[float] = None) -> tuple[Any, float]:
        """Remove an item, blocking while the buffer is empty. Returns (item, seconds waited)."""
        t0 = time.perf_counter()
        if not self._full.acquire(blocking=True, timeout=timeout):    # wait(full)
            raise TimeoutError("buffer empty")
        waited = time.perf_counter() - t0
        with self._mutex:                                             # wait(mutex)
            item = self._items.popleft()
            size = len(self._items)
        self._empty.release()                                         # signal(empty)
        if item is not _STOP:
            _record(self._log, "consume", "buffer", f"{item} size={size}/{self.capacity}")
        return item, waited

    def __len__(self) -> int:
        with self._mutex:
            return len(self._items)


@dataclass
class ProducerConsumerResult:
    producers: int
    consumers: int
    buffer_size: int
    produced: int
    consumed: int
    duplicates: int
    missing: int
    max_occupancy: int
    producer_wait_avg: float
    consumer_wait_avg: float
    elapsed: float
    per_consumer: dict = field(default_factory=dict)

    @property
    def consistent(self) -> bool:
        return (self.duplicates == 0 and self.missing == 0
                and self.max_occupancy <= self.buffer_size)

    def summary(self) -> str:
        status = "consistent" if self.consistent else "INCONSISTENT"
        return (f"{self.producers} producers / {self.consumers} consumers, buffer={self.buffer_size}: "
                f"produced={self.produced}, consumed={self.consumed}, "
                f"duplicates={self.duplicates}, missing={self.missing}, "
                f"max occupancy={self.max_occupancy} -> {status}\n"
                f"  avg wait: producers {self.producer_wait_avg * 1000:.2f} ms "
                f"(buffer full), consumers {self.consumer_wait_avg * 1000:.2f} ms (buffer empty); "
                f"total {self.elapsed * 1000:.1f} ms")


def run_producer_consumer(producers: int = 2, consumers: int = 2, items_per_producer: int = 20,
                          buffer_size: int = 5, produce_time: float = 0.001,
                          consume_time: float = 0.002,
                          log: Optional[EventLog] = None) -> ProducerConsumerResult:
    if producers < 1 or consumers < 1 or items_per_producer < 0:
        raise ValueError("need at least one producer and one consumer")

    buffer = BoundedBuffer(buffer_size, log)
    stats_lock = threading.Lock()
    producer_waits: list[float] = []
    consumer_waits: list[float] = []
    consumed: list[tuple[int, int]] = []
    per_consumer: dict[str, int] = {}

    def producer(pid: int) -> None:
        for seq in range(items_per_producer):
            time.sleep(produce_time)              # "make" the item
            waited = buffer.put((pid, seq))
            with stats_lock:
                producer_waits.append(waited)

    def consumer() -> None:
        name = threading.current_thread().name
        count = 0
        while True:
            item, waited = buffer.get()
            if item is _STOP:
                break
            with stats_lock:
                consumer_waits.append(waited)
                consumed.append(item)
            count += 1
            time.sleep(consume_time)              # "use" the item
        with stats_lock:
            per_consumer[name] = count

    prod_threads = [threading.Thread(target=producer, args=(i,), name=f"Producer{i}")
                    for i in range(producers)]
    cons_threads = [threading.Thread(target=consumer, name=f"Consumer{i}")
                    for i in range(consumers)]

    t0 = time.perf_counter()
    for t in cons_threads + prod_threads:
        t.start()
    for t in prod_threads:
        t.join()
    for _ in cons_threads:                         # one poison pill per consumer
        buffer.put(_STOP)
    for t in cons_threads:
        t.join()
    elapsed = time.perf_counter() - t0

    expected = {(p, s) for p in range(producers) for s in range(items_per_producer)}
    return ProducerConsumerResult(
        producers=producers, consumers=consumers, buffer_size=buffer_size,
        produced=len(expected), consumed=len(consumed),
        duplicates=len(consumed) - len(set(consumed)),
        missing=len(expected - set(consumed)),
        max_occupancy=buffer.max_occupancy,
        producer_wait_avg=sum(producer_waits) / len(producer_waits) if producer_waits else 0.0,
        consumer_wait_avg=sum(consumer_waits) / len(consumer_waits) if consumer_waits else 0.0,
        elapsed=elapsed, per_consumer=per_consumer,
    )
