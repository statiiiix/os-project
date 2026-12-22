"""Shared instrumentation for the synchronization simulations.

* EventLog      - thread-safe timeline of what every thread did (for CLI/GUI display).
* WaitForGraph  - resource-allocation / wait-for graph used for deadlock detection.
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional


@dataclass(frozen=True)
class Event:
    t: float          # seconds since the log was created
    thread: str       # name of the thread that produced the event
    action: str       # e.g. "acquire", "release", "wait", "produce", "deadlock"
    resource: str = ""
    detail: str = ""

    def __str__(self) -> str:
        parts = [f"{self.t * 1000:8.1f} ms", f"{self.thread:<14}", self.action]
        if self.resource:
            parts.append(self.resource)
        if self.detail:
            parts.append(f"({self.detail})")
        return "  ".join(parts)


class EventLog:
    """Thread-safe event recorder.

    ``on_event`` is called for every event as it happens, so a GUI can animate
    the simulation live. Keep the callback fast: it runs on the worker thread.
    """

    def __init__(self, on_event: Optional[Callable[[Event], None]] = None,
                 max_events: int = 10_000):
        self._lock = threading.Lock()
        self._events: list[Event] = []
        self._start = time.perf_counter()
        self._on_event = on_event
        self.max_events = max_events

    def record(self, action: str, resource: str = "", detail: str = "") -> Event:
        event = Event(time.perf_counter() - self._start,
                      threading.current_thread().name, action, resource, detail)
        with self._lock:
            if len(self._events) < self.max_events:
                self._events.append(event)
        if self._on_event is not None:
            self._on_event(event)
        return event

    def events(self) -> list[Event]:
        with self._lock:
            return list(self._events)

    def __len__(self) -> int:
        with self._lock:
            return len(self._events)

    def dump(self, limit: Optional[int] = None) -> str:
        events = self.events()
        if limit is not None:
            events = events[:limit]
        return "\n".join(str(e) for e in events)


def _record(log: Optional[EventLog], action: str, resource: str = "", detail: str = "") -> None:
    """Record to ``log`` if one was given (scenarios accept log=None)."""
    if log is not None:
        log.record(action, resource, detail)


class WaitForGraph:
    """Resource-allocation graph: which thread holds each resource and which
    resource each thread is waiting for.

    Thread T1 waits for R, R is held by T2, T2 waits for ... -> back to T1
    is a cycle, and a cycle among non-preemptible locks is a deadlock
    (all four Coffman conditions hold).

    To avoid false cycles, callers must call ``released`` *before* actually
    releasing the lock and ``acquired`` *after* actually acquiring it.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._holder: dict[str, str] = {}   # resource -> thread
        self._waiting: dict[str, str] = {}  # thread -> resource

    def waiting(self, thread: str, resource: str) -> None:
        with self._lock:
            self._waiting[thread] = resource

    def acquired(self, thread: str, resource: str) -> None:
        with self._lock:
            self._holder[resource] = thread
            if self._waiting.get(thread) == resource:
                del self._waiting[thread]

    def released(self, thread: str, resource: str) -> None:
        with self._lock:
            if self._holder.get(resource) == thread:
                del self._holder[resource]

    def stop_waiting(self, thread: str) -> None:
        with self._lock:
            self._waiting.pop(thread, None)

    def find_cycle(self) -> Optional[list[tuple[str, str]]]:
        """Return the deadlock cycle as [(thread, resource_it_waits_for), ...]
        or None if the graph has no cycle."""
        with self._lock:
            holder = dict(self._holder)
            waiting = dict(self._waiting)

        for start in waiting:
            path: list[str] = []
            thread: Optional[str] = start
            while thread is not None:
                if thread in path:
                    cycle = path[path.index(thread):]
                    return [(t, waiting[t]) for t in cycle]
                if thread not in waiting:
                    break
                path.append(thread)
                thread = holder.get(waiting[thread])
        return None

    @staticmethod
    def describe(cycle: list[tuple[str, str]]) -> str:
        """Human-readable cycle, e.g. 'P0 -waits-> fork1 (held by P1) -> ...'."""
        steps = []
        for i, (thread, resource) in enumerate(cycle):
            next_thread = cycle[(i + 1) % len(cycle)][0]
            steps.append(f"{thread} waits for {resource} (held by {next_thread})")
        return " -> ".join(steps)
