"""Process Synchronization service for the OS simulation project.

Public API (what the team's CLI/GUI should call):

    from process_sync import (run_race_demo, run_producer_consumer,
                              run_readers_writers, run_dining_philosophers,
                              DeadlockAdvisor, EventLog)

Every ``run_*`` function accepts ``log=EventLog(on_event=callback)`` so a GUI
can show events live, and returns a result object with ``.summary()``.
"""
from .ai_advisor import DeadlockAdvisor, Recommendation
from .dining import STRATEGIES, DiningResult, run_dining_philosophers
from .monitor import Event, EventLog, WaitForGraph
from .producer_consumer import BoundedBuffer, ProducerConsumerResult, run_producer_consumer
from .race import RaceResult, run_race_demo
from .readers_writers import ReadersWritersResult, ReadWriteLock, run_readers_writers

__all__ = [
    "run_race_demo", "run_producer_consumer", "run_readers_writers", "run_dining_philosophers",
    "DeadlockAdvisor", "Recommendation", "EventLog", "Event", "WaitForGraph",
    "BoundedBuffer", "ReadWriteLock", "STRATEGIES",
    "RaceResult", "ProducerConsumerResult", "ReadersWritersResult", "DiningResult",
]
