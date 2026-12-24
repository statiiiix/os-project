# Lab Project Part I: Process Synchronization

**Service:** #1 Process Synchronization
**Goal:** Coordinate multiple threads that access shared resources so that concurrent execution does not cause race conditions, inconsistent data or deadlock.

---

## 1. Scope

The service simulates four classic synchronization problems. Each one runs first **without** synchronization, so the failure is visible, and then **with** it, so the fix is visible.

| # | Scenario | Shared resource | Problem shown | Mechanism used |
|---|----------|-----------------|---------------|----------------|
| 1 | Race condition | Shared counter | Lost updates | Mutex (`threading.Lock`) |
| 2 | Producer–Consumer | Bounded buffer | Overflow and underflow, lost or duplicated items | 2 counting semaphores + mutex |
| 3 | Readers–Writers | Shared record | Half-written reads, writers overlapping | Writer-preferring read-write lock (`threading.Condition`) |
| 4 | Dining Philosophers | Forks (locks) | Deadlock (circular wait) | Detection: wait-for graph. Prevention: resource ordering, or a waiter semaphore |

**AI module (bonus):** a deadlock-risk advisor. It is a logistic regression model trained on 120 real simulation runs. It predicts how likely a workload is to deadlock and recommends a prevention strategy. Test accuracy is about 93%.

## 2. OS concepts covered

- **Critical section:** mutual exclusion, progress and bounded waiting.
- **Mutex vs. semaphore:** a binary lock compared with counting semaphores (`empty`, `full`).
- **Monitors / condition variables:** the read-write lock is built on `Condition.wait()` and `notify_all()`.
- **Starvation:** the read-write lock prefers writers, so new readers queue behind a waiting writer.
- **Deadlock (Coffman conditions):** mutual exclusion, hold-and-wait, no preemption, circular wait.
  - *Detection:* cycle search on the wait-for (resource-allocation) graph.
  - *Recovery:* the watchdog signals every thread to release its resources and back off.
  - *Prevention:* resource ordering, or admitting at most N−1 philosophers. Both break circular wait.

## 3. Architecture

```
                 ┌────────────────────────────────────────────┐
  Team CLI/GUI ─▶│ process_sync  (public API in __init__.py)  │
  (member #7)    ├────────────────────────────────────────────┤
                 │ race.py            run_race_demo()         │
                 │ producer_consumer  run_producer_consumer() │
                 │ readers_writers    run_readers_writers()   │
                 │ dining.py          run_dining_philosophers │
                 │ ai_advisor.py      DeadlockAdvisor         │
                 ├────────────────────────────────────────────┤
                 │ monitor.py  EventLog (timeline, live       │
                 │             callback) + WaitForGraph       │
                 └────────────────────────────────────────────┘
       Accounting (#9) can read EventLog;  Error handling (#10) gets ValueError
```

- Every `run_*` function returns a result object with numbers and `.summary()`. The GUI shows the numbers and the CLI prints the summary.
- Every `run_*` function accepts `log=EventLog(on_event=callback)`, so a GUI can animate each acquire, release, wait, produce, consume and deadlock event as it happens.
- Invalid parameters raise `ValueError`, which the CLI reports without crashing. This is the hook for the error-handling service.

## 4. Wireframe: Synchronization panel in the OS GUI

```
┌─ MiniOS ─────────────────────────────────────────────────────────────────┐
│ [Scheduler] [Memory] [Files] [I/O] [■ Sync] [IPC] [Accounting] [Security]│
├──────────────────────────────────────────────────────────────────────────┤
│ Scenario: (•) Race  ( ) Producer–Consumer  ( ) Readers–Writers           │
│           ( ) Dining Philosophers                                        │
│ Threads [ 4 ]  Iterations [1000]  Buffer [5]  Strategy [ordered ▾]       │
│ [x] Use synchronization                      [ Run ▶ ]  [ Reset ]        │
├───────────────────────────────┬──────────────────────────────────────────┤
│ LIVE VIEW                     │ EVENT LOG                                │
│  P0 ● fork0 ─ fork1           │  12.3 ms P0 acquire fork0                │
│  P1 ◐ waiting fork2           │  12.9 ms P1 wait    fork2                │
│  P2 ● eating                  │  13.4 ms P2 eat     meal 1               │
│  Buffer [■■■□□] 3/5           │  ...                                     │
├───────────────────────────────┴──────────────────────────────────────────┤
│ RESULTS  expected 4000 | actual 4000 | lost 0 | ✓ consistent | 50 ms     │
├──────────────────────────────────────────────────────────────────────────┤
│ 🤖 AI ADVISOR  Risk of deadlock: 99% HIGH  main factor: hold-wait ratio  │
│    Recommended: resource ordering        [ Apply ]  [ Verify by running ]│
└──────────────────────────────────────────────────────────────────────────┘
```

## 5. Python libraries researched

| Library | Used for | Why |
|---------|----------|-----|
| `threading` | `Thread`, `Lock`, `Semaphore`, `Condition`, `Event`, `Barrier` | Standard library. Provides the multithreading the lab requires and every primitive these problems need. |
| `collections.deque` | Bounded buffer storage | Appends and pops at both ends in O(1). |
| `time.perf_counter` | Wait times, elapsed time, event timestamps | High-resolution, monotonic clock. |
| `dataclasses` | Result objects | Clean structured results for the GUI and accounting. |
| `random` (seeded) | Think-time jitter, training data | Simulations can be repeated with the same seed. |
| `json`, `pathlib` | Saving and loading the AI model | No extra dependencies. |
| `argparse` | Demo CLI | Standard command-line parsing. |
| `unittest` | Automated tests (12) | Standard library, so teammates need nothing extra. |
| `multiprocessing` *(considered)* | `Lock`, `Semaphore`, `Queue` for real processes | Same API as `threading`, so it would be easy to switch. IPC (#2) is a natural place to use it. |
| `queue.Queue` *(considered)* | Ready-made thread-safe buffer | Not used, so the semaphore logic stays visible for teaching. |
| `scikit-learn` / `numpy` *(considered)* | AI model | Not used: the regression is written from scratch so the AI is easy to explain and needs no installs. |
| `tkinter` *(planned)* | GUI panel | Standard library. Its `after()` loop can safely consume `EventLog` callbacks. |

## 6. How the AI advisor works

1. **Data:** run the naive dining-philosophers simulation 120 times with random settings. The settings are the number of philosophers, meals, think time, eat time and the delay between picking up forks. Each run is labeled 1 if the watchdog detected a deadlock, otherwise 0.
2. **Features:** the raw settings plus the *hold-and-wait ratio*: the share of each cycle spent holding one fork while waiting for the other.
3. **Model:** logistic regression with standardized features, trained by gradient descent with L2 regularization. The split is 75% train and 25% test: train accuracy 98%, test accuracy 93%.
4. **Output:** the risk probability, the feature that pushes the risk most, and a recommendation: *ordered* if risk ≥ 60%, *waiter* if it is 25–60%, otherwise *naive* with the watchdog left on.
5. **Verification:** `advise --verify` runs the simulation to show the prediction was right.

## 7. How to run

```bash
python3 -m process_sync all              # every demo, for a presentation
python3 -m process_sync dining -v        # with event log
python3 -m process_sync advise --grab 0.002 --verify
python3 -m process_sync train            # retrain the AI model
python3 -m unittest discover -s tests -v
```

## 8. Plan for Part II

- Tkinter panel following the wireframe above, built with member #7.
- Send `EventLog` statistics such as wait times and lost updates to Accounting (#9).
- Optionally, a `multiprocessing` version of producer–consumer to show synchronization between real processes.
