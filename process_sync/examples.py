"""Ready-made examples for the sandbox: the well-known synchronization problems, and how to solve them.

An example only fills in processes, files and semaphores. Nothing in the result is planned: the sandbox
runs these programs like any other, and reports what really happened.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .sandbox import FOREVER, SETTINGS, Sandbox


@dataclass(frozen=True)
class Setup:
    """Processes that are ready to run. ``watch`` says what to look at, and ``why`` explains it."""
    processes: tuple            # (program, how many times)
    watch: str
    why: str
    files: dict = field(default_factory=dict)
    semaphores: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Example:
    name: str
    problem: Setup
    fixed: Setup | None = None      # None: this one only shows the problem


def lines(program: str) -> str:
    return program.replace("; ", "\n")


def move(first: str, second: str, source: str, target: str, amount: int) -> str:
    """Move money between two files, and lock both of them, in the given order."""
    return lines(f"lock {first}; lock {second}; read {source}; add -{amount}; write {source}; "
                 f"read {target}; add {amount}; write {target}; unlock {second}; unlock {first}")


DEPOSIT = lines("read balance.txt; add 50; write balance.txt")
SAFE_DEPOSIT = lines("lock balance.txt; read balance.txt; add 50; write balance.txt; unlock balance.txt")
SAVINGS, CHECKING = "savings.txt", "checking.txt"
MONEY = {SAVINGS: "100", CHECKING: "100"}

EXAMPLES = [
    Example(
        "Race condition",
        Setup(((DEPOSIT, 1), (DEPOSIT, 1)),
              "P1 and P2 each add 50 to a balance of 100. It should end at 200, but it ends at 150.",
              "Both read 100 before either of them wrote. Each one calculated 150 on its own, so the second write "
              "replaced the first, and one deposit is lost.",
              {"balance.txt": "100"}),
        Setup(((SAFE_DEPOSIT, 1), (SAFE_DEPOSIT, 1)),
              "The same two deposits, now with a lock. P2 waits, and the balance ends at 200.",
              "Read, add and write are a critical section. The lock lets one process at a time inside (mutual "
              "exclusion), so P2 reads the balance only after P1 has saved it.",
              {"balance.txt": "100"})),
    Example(
        "One process ignores the lock",
        Setup(((SAFE_DEPOSIT, 1), (DEPOSIT, 1)),
              "P1 uses a lock, but P2 does not. The balance should end at 200, and a deposit is still lost.",
              "A lock does not close the file. It is an agreement: it only stops processes that also ask for the lock. "
              "P2 never asks, so it walks into the critical section of P1.",
              {"balance.txt": "100"}),
        Setup(((SAFE_DEPOSIT, 1), (SAFE_DEPOSIT, 1)),
              "Now P2 asks for the lock too. It waits for P1, and the balance ends at 200.",
              "Every process that uses the file follows the same rule, so only one is in the critical section at a time.",
              {"balance.txt": "100"})),
    Example(
        "Deadlock",
        Setup(((move(SAVINGS, CHECKING, SAVINGS, CHECKING, 20), 1), (move(CHECKING, SAVINGS, CHECKING, SAVINGS, 10), 1)),
              "P1 locks savings.txt and P2 locks checking.txt. Then each one wants the other file, and both stop.",
              "P1 waits for P2, and P2 waits for P1. Neither gives up the lock it has, so this circle never ends. "
              "You can kill one of them, or turn on End deadlocks.",
              MONEY)),
    Example(
        "Forgotten unlock",
        Setup(((lines("lock balance.txt; read balance.txt; add 50; write balance.txt"), 2), (SAFE_DEPOSIT, 1)),
              "P1 makes two deposits, but never unlocks the file. It gets stuck in its second round, and P2 waits too.",
              "In round 2, P1 asks for a lock that it already has. It waits for itself, so nobody will ever unlock the "
              "file. This is a deadlock with only one process in it.",
              {"balance.txt": "100"}),
        Setup(((SAFE_DEPOSIT, 2), (SAFE_DEPOSIT, 1)),
              "P1 unlocks the file after every deposit. All three deposits arrive, and the balance ends at 250.",
              "Every lock needs an unlock on the way out of the critical section. Then the next process can go in.",
              {"balance.txt": "100"})),
    Example(
        "Starvation",
        Setup(((lines("wait reader1; read news.txt; signal reader2"), FOREVER),
               (lines("wait reader2; read news.txt; signal reader1"), FOREVER),
               (lines("wait writer; set 2; write news.txt"), 1)),
              "P3 wants to write. The rounds of the readers P1 and P2 go up, but P3 stays blocked. Move the speed to "
              "Fast to see it sooner, and press Pause to end it.",
              "The readers always let each other in and never signal the writer. This is not a deadlock, because work "
              "still gets done. It is unfair: P3 could go on, but it never gets a turn.",
              {"news.txt": "1"}, {"reader1": 1, "reader2": 0, "writer": 0}),
        Setup(((lines("lock news.txt; read news.txt; unlock news.txt"), FOREVER),
               (lines("lock news.txt; read news.txt; unlock news.txt"), FOREVER),
               (lines("lock news.txt; set 2; write news.txt; unlock news.txt"), 1)),
              "P3 soon gets its turn and finishes, while the readers go on. Press Pause to end it.",
              "Now all three wait in one line for the same lock, and the one that waited longest is next. "
              "With a fair line, nobody can wait forever.",
              {"news.txt": "1"})),
    Example(
        "Producer and consumer",
        Setup(((lines("take queue.txt; work"), 4), (lines("set 7; put queue.txt; work"), 4)),
              "P1 is the consumer and P2 is the producer. P1 tries to take a value while the queue is empty.",
              "Nothing tells the consumer whether there is something to take, so it does not wait for the producer. "
              "In the same way, a fast producer would never know that the queue is full.",
              {"queue.txt": ""}),
        Setup(((lines("wait items; take queue.txt; signal free"), 4), (lines("wait free; set 7; put queue.txt; signal items"), 4)),
              "P1 waits until P2 has put something in the queue. Every value is taken once, and nothing goes wrong.",
              "Two semaphores count for them. items is how many values are ready, so the consumer waits at 0. "
              "free is how many places are left (2), so the producer waits when the queue is full.",
              {"queue.txt": ""}, {"items": 0, "free": 2})),
    Example(
        "Readers and writers",
        Setup(((lines("read news.txt; work; work; work; check news.txt"), 1), (lines("set 2; write news.txt"), 1)),
              "P1 is reading news.txt. P2 changes it before P1 is done, and the check of P1 finds that.",
              "The writer did not wait for the reader. P1 goes on with old text, so the first and the last part of what "
              "it read may not belong together.",
              {"news.txt": "1"}),
        Setup(((lines("lock news.txt; read news.txt; work; work; work; check news.txt; unlock news.txt"), 1),
               (lines("lock news.txt; set 2; write news.txt; unlock news.txt"), 1)),
              "P2 waits until P1 has finished reading. The check finds no change.",
              "Reader and writer use the same lock, so the text cannot change in the middle. A real system often lets "
              "several readers in together, because reading alone changes nothing.",
              {"news.txt": "1"})),
]


def load(box: Sandbox, setup: Setup, old_files=()) -> set[str]:
    """Put the processes in the sandbox. They wait until somebody runs them.

    ``old_files`` are the files that an earlier example made. Returns the ones that this example made.
    """
    for name in SETTINGS:               # an example shows what happens without help from the OS
        if getattr(box, name):
            box.set_option(name, False)
    for name in set(old_files) & set(box.files):
        box.delete_file(name)
    box.reset()                         # after the cleaning up, so that the history starts empty
    made = {name for name in setup.files if name not in box.files}
    for name, text in setup.files.items():
        box.set_file(name, text)
    for name, value in setup.semaphores.items():
        box.set_semaphore(name, value)
    for program, repeat in setup.processes:
        box.create(program, repeat)
    return made
