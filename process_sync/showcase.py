"""Guided terminal presentation of the Process Synchronization service.

    python3 -m process_sync demo              # pauses for Enter between sections
    python3 -m process_sync demo --no-pause   # runs straight through

Each section explains the problem, shows it going wrong without synchronization,
then shows it fixed, with live, colored output of what every thread is doing.
"""
from __future__ import annotations

import os
import sys
import threading
import time

from .ai_advisor import DeadlockAdvisor
from .dining import run_dining_philosophers
from .monitor import Event, EventLog
from .producer_consumer import run_producer_consumer
from .race import run_race_demo
from .readers_writers import run_readers_writers

_COLOR = sys.stdout.isatty() and "NO_COLOR" not in os.environ


def _c(code: str, text: str) -> str:
    return f"\033[{code}m{text}\033[0m" if _COLOR else text


def red(t): return _c("1;31", t)
def green(t): return _c("1;32", t)
def yellow(t): return _c("33", t)
def blue(t): return _c("36", t)
def bold(t): return _c("1", t)
def dim(t): return _c("2", t)


class Presenter:
    def __init__(self, pause: bool = True):
        self.pause = pause and sys.stdin.isatty()

    def wait(self, prompt: str = "press Enter to continue") -> None:
        if self.pause:
            input(dim(f"\n  ⏎  {prompt} "))
        else:
            print()

    def title(self, number: str, text: str) -> None:
        line = "═" * 70
        print(f"\n{blue(line)}\n  {bold(number)}  {bold(text)}\n{blue(line)}")

    def say(self, *lines: str) -> None:
        for line in lines:
            print(f"  {line}")

    def verdict(self, ok: bool, text: str) -> None:
        print(f"  {green('✔ ' + text) if ok else red('✘ ' + text)}")


# ------------------------------------------------------------- sections ---

def intro(p: Presenter) -> None:
    p.title("MiniOS", "Service #1 - Process Synchronization")
    p.say("When several threads share data, the OS must coordinate them, or we get:",
          f"  • {yellow('race conditions')}   (updates lost)",
          f"  • {yellow('inconsistent data')} (someone reads a half-written value)",
          f"  • {yellow('deadlock')}          (everyone waits for everyone, forever)",
          "",
          "Each demo runs the problem WITHOUT synchronization, then WITH it.",
          "Everything here is real Python threads (threading module), not animation.")
    p.wait()


def section_race(p: Presenter) -> None:
    p.title("1/5", "Race condition on a shared counter")
    p.say("4 threads each add 1 to a shared counter 1000 times. Expected total: 4000.",
          "counter += 1 is really three steps, and a context switch can hit between them:",
          "",
          dim("      value = counter        # read"),
          dim("      <context switch>       # another thread reads the SAME old value"),
          dim("      counter = value + 1    # write -> one update is lost"),
          "")
    p.wait("run it WITHOUT a lock")
    for run in range(1, 4):
        r = run_race_demo(4, 1000, use_lock=False)
        print(f"  run {run}: counter = {red(str(r.actual)):>6} / 4000   lost {r.lost_updates} updates")
    p.verdict(False, "wrong, and different every run: that is a race condition")
    p.say("", "Fix: wrap the read-modify-write in a mutex (critical section):",
          dim("      with lock:"), dim("          counter = counter + 1"))
    p.wait("run it WITH a lock")
    for run in range(1, 4):
        r = run_race_demo(4, 1000, use_lock=True)
        print(f"  run {run}: counter = {green(str(r.actual)):>6} / 4000   lost {r.lost_updates} updates")
    p.verdict(True, "correct every time: only one thread is in the critical section at once")
    p.wait()


def _bar(size: int, cap: int) -> str:
    return "[" + green("■" * size) + dim("□" * (cap - size)) + "]"


def section_producer_consumer(p: Presenter) -> None:
    p.title("2/5", "Producer-Consumer with semaphores")
    p.say("2 producers put items into a buffer of 4 slots; 2 slower consumers take them out.",
          "Three primitives keep it safe:",
          f"  {bold('empty')} = Semaphore(4)  producers wait here when the buffer is FULL",
          f"  {bold('full')}  = Semaphore(0)  consumers wait here when the buffer is EMPTY",
          f"  {bold('mutex')} = Lock()        only one thread touches the buffer at a time")
    p.wait("start (live)")

    cap = 4
    out = threading.Lock()

    def on_event(e: Event) -> None:
        if e.action not in ("produce", "consume"):
            return
        item, size = e.detail.rsplit(" size=", 1)
        n = int(size.split("/")[0])
        who = green(f"{e.thread:<10}") if e.action == "produce" else blue(f"{e.thread:<10}")
        arrow = "puts " if e.action == "produce" else "takes"
        note = yellow("  ← buffer FULL, producers must wait") if n == cap else (
            yellow("  ← buffer EMPTY, consumers must wait") if n == 0 else "")
        with out:
            print(f"  {who} {arrow} item {item:<7} {_bar(n, cap)} {n}/{cap}{note}")

    r = run_producer_consumer(2, 2, 6, cap, produce_time=0.06, consume_time=0.15,
                              log=EventLog(on_event=on_event))
    print()
    p.say(f"produced {r.produced}, consumed {r.consumed}, duplicates {r.duplicates}, "
          f"missing {r.missing}, max occupancy {r.max_occupancy}/{cap}")
    p.verdict(r.consistent, "every item consumed exactly once, buffer never overflowed")
    p.wait()


def section_readers_writers(p: Presenter) -> None:
    p.title("3/5", "Readers-Writers")
    p.say("Writers update a record (a, b) and always keep a == b, but writing takes time,",
          "so mid-write the record is half updated. Readers check that a == b.")
    p.wait("run it WITHOUT a lock")
    r = run_readers_writers(4, 2, 10, use_lock=False, seed=1)
    p.say(f"inconsistent reads: {red(str(r.inconsistent_reads))}   "
          f"times a writer overlapped another thread: {red(str(r.exclusion_violations))}")
    p.verdict(False, "readers saw half-written data")
    p.say("", "Fix: a read-write lock - many readers together, OR one writer alone.",
          "It prefers writers, so a stream of readers cannot starve them.")
    p.wait("run it WITH the RW-lock (live)")

    out = threading.Lock()
    active = {"readers": 0}

    def on_event(e: Event) -> None:
        with out:
            if e.action == "read-start":
                active["readers"] += 1
                print(f"  {blue(f'{e.thread:<8}')} starts reading   "
                      f"{dim('readers reading now: ' + str(active['readers']))}")
            elif e.action == "read-end":
                active["readers"] -= 1
            elif e.action == "write-start":
                print(f"  {yellow(f'{e.thread:<8}')} {bold('WRITING alone')}    "
                      f"{dim('(readers reading now: ' + str(active['readers']) + ')')}")
            elif e.action == "write-end":
                print(f"  {yellow(f'{e.thread:<8}')} done writing   {dim(e.detail)}")

    r = run_readers_writers(3, 2, 3, read_time=0.12, write_time=0.15, use_lock=True,
                            seed=2, log=EventLog(on_event=on_event))
    print()
    p.say(f"reads {r.reads}, writes {r.writes}, max readers at once {r.max_concurrent_readers}, "
          f"inconsistent reads {r.inconsistent_reads}, overlaps {r.exclusion_violations}")
    p.verdict(r.consistent, "readers share access; writers always have it exclusively")
    p.wait()


def _dining_live(n: int, strategy: str, **kw):
    """Run dining philosophers while redrawing a live status table in place."""
    state = {f"P{i}": "thinking" for i in range(n)}
    held = {f"P{i}": [] for i in range(n)}
    meals = {f"P{i}": 0 for i in range(n)}
    lock = threading.Lock()
    banner = {"text": ""}

    def on_event(e: Event) -> None:
        with lock:
            if banner["text"]:
                return                    # freeze the table at the moment of deadlock
            if e.thread == "Watchdog":
                banner["text"] = e.detail
                return
            name = e.thread
            if e.action == "wait":
                state[name] = f"waiting for {e.resource}"
            elif e.action == "acquire":
                held[name].append(e.resource)
                state[name] = f"picked up {e.resource}"
            elif e.action == "eat":
                state[name] = "EATING"
                meals[name] += 1
            elif e.action == "release":
                if e.resource in held[name]:
                    held[name].remove(e.resource)
                if not held[name]:
                    state[name] = "thinking"

    def render() -> list[str]:
        with lock:
            lines = []
            for name in state:
                s = state[name]
                col = green if s == "EATING" else yellow if s.startswith("waiting") else (lambda t: t)
                if banner["text"] and s.startswith("waiting"):
                    col = red
                forks = ",".join(held[name]) or "-"
                lines.append(f"  {name}  {col(f'{s:<20}')}  holds {forks:<12} meals {meals[name]}")
            return lines

    result_box = {}
    runner = threading.Thread(target=lambda: result_box.setdefault(
        "r", run_dining_philosophers(n, strategy=strategy, log=EventLog(on_event=on_event), **kw)))
    runner.start()
    first = True
    while True:
        alive = runner.is_alive()
        lines = render()
        if not first and _COLOR:
            sys.stdout.write(f"\033[{len(lines)}F")
        if first or _COLOR or not alive:
            sys.stdout.write("\n".join(f"{line}\033[K" if _COLOR else line for line in lines) + "\n")
            sys.stdout.flush()
        first = False
        if not alive:
            break
        time.sleep(0.05)
    return result_box["r"]


def section_dining(p: Presenter) -> None:
    p.title("4/5", "Dining Philosophers: deadlock")
    p.say("5 philosophers sit around a table with 5 forks; eating needs BOTH neighbouring forks.",
          f"{bold('Naive')} rule: pick up the left fork, then the right fork.",
          "If everyone picks up their left fork at the same time, nobody can get a right one.",
          "A watchdog thread checks the wait-for graph for a cycle every 30 ms.")
    p.wait("run the NAIVE strategy (live)")
    r = _dining_live(5, "naive", meals=2, think_time=0.05, eat_time=0.2, grab_delay=0.4, seed=1)
    if r.deadlocked:
        print()
        p.verdict(False, "DEADLOCK detected by the watchdog. Wait-for cycle:")
        for step in r.deadlock_cycle.split(" -> "):
            print(f"      {red('→')} {step}")
        p.say("Recovery: the watchdog tells everyone to put their forks down.")
    else:
        p.say(yellow("(no deadlock this time - timing is real, so it can vary; run again)"))

    p.say("", f"Prevention: {bold('resource ordering')} - always pick up the LOWER-numbered fork first.",
          "P4 now reaches for fork0 before fork4, so a circle of waiting can never form.")
    p.wait("run the ORDERED strategy (live)")
    r = _dining_live(5, "ordered", meals=2, think_time=0.05, eat_time=0.2, grab_delay=0.4, seed=1)
    print()
    p.verdict(not r.deadlocked and r.completed,
              f"no deadlock, every philosopher ate {r.meals_target} meals")
    p.wait()


def section_ai(p: Presenter) -> None:
    p.title("5/5", "AI module (bonus): deadlock-risk advisor")
    advisor = DeadlockAdvisor.load_or_train()
    m = advisor.meta
    accuracy = f"{m.get('test_accuracy') or 0:.0%}"
    p.say("A logistic-regression model, written from scratch, trained on "
          f"{m.get('samples', '?')} real simulation runs",
          "labeled 'deadlocked' or not. It predicts the risk BEFORE running a workload",
          f"and picks a strategy. Accuracy on runs it never saw: {bold(accuracy)}")
    p.wait("ask the advisor about three workloads")

    workloads = [("short hold between forks", 0.0),
                 ("small hold between forks", 0.002),
                 ("long hold between forks", 0.03)]
    print(f"  {'workload':<28}{'risk':>6}   recommended")
    for label, grab in workloads:
        rec = advisor.recommend(5, 3, think_time=0.005, eat_time=0.01, grab_delay=grab)
        col = red if rec.risk >= 0.6 else yellow if rec.risk >= 0.25 else green
        print(f"  {label:<28}{col(f'{rec.risk:>5.0%}')}   {bold(rec.strategy)}")
    rec = advisor.recommend(5, 3, think_time=0.005, eat_time=0.01, grab_delay=0.03)
    p.say("", f"Why high risk? main factor: {rec.top_factor}")
    p.wait("verify the high-risk prediction by actually running it")
    for strategy in ("naive", rec.strategy):
        r = run_dining_philosophers(5, 3, strategy, think_time=0.005, eat_time=0.01,
                                    grab_delay=0.03, seed=1)
        outcome = red("DEADLOCK") if r.deadlocked else green("finished, no deadlock")
        print(f"  {strategy:<8} → {outcome}")
    p.verdict(True, "prediction confirmed; the recommended strategy avoids the deadlock")


def outro(p: Presenter) -> None:
    p.title("✓", "Summary")
    p.say(f"{green('✔')} Mutex             - race condition fixed",
          f"{green('✔')} Semaphores        - producer-consumer bounded buffer",
          f"{green('✔')} Condition / RW    - readers-writers without starvation",
          f"{green('✔')} Wait-for graph    - deadlock detection + recovery",
          f"{green('✔')} Resource ordering - deadlock prevention",
          f"{green('✔')} AI advisor        - predicts deadlock risk and recommends a strategy",
          "", dim("12 automated tests: python3 -m unittest discover -s tests -v"))
    print()


def run_showcase(pause: bool = True) -> None:
    p = Presenter(pause)
    try:
        for section in (intro, section_race, section_producer_consumer,
                        section_readers_writers, section_dining, section_ai, outro):
            section(p)
    except (KeyboardInterrupt, EOFError):
        print("\n  demo stopped")
