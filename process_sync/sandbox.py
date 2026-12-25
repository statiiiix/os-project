"""An open sandbox for processes that share files.

The user writes what each process does, one instruction on a line. Every process
is a real thread. The CPU goes to one process at a time, for one instruction, so
another process can always come in between two instructions.

With the team's scheduler (``cpu``), every process is also an app of the OS. Before
each instruction it needs time on a real CPU, and the scheduler decides who gets that
first. ``cpu`` has start(sandbox, process), run(process) and end(process, state, why).

Nothing is planned to fail. The sandbox does what the processes say, and only
reports what really happened: overwritten work, deadlocks, crashes.
"""
from __future__ import annotations

import gc
import random
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Optional

INFO, WAIT, GOOD, BAD, USER = "info", "wait", "good", "bad", "user"
READY, RUNNING, BLOCKED, STOPPED = "ready", "running", "blocked", "stopped"
FINISHED, KILLED, CRASHED = "finished", "killed", "crashed"
ENDED = (FINISHED, KILLED, CRASHED)
MOST_PROCESSES = 12
LONG_WAIT = 8         # starvation: a wait of this many instructions for every process that exists
FOREVER = 0

# The settings of the OS: attribute of the sandbox, and its name on the screen.
SETTINGS = {"protect": "Lock files", "prevent": "Prevent deadlocks", "recover": "End deadlocks",
            "random_order": "Random order"}

# instruction: (what follows it, what it does)
INSTRUCTIONS = {
    "read": ("file", "copy the file into the process's own memory"),
    "add": ("value", "add a number, a text, or another file's number to the memory"),
    "set": ("value", "put this value in the memory"),
    "write": ("file", "save the memory in the file"),
    "check": ("file", "report a problem if the file changed after it was read"),
    "put": ("file", "add the memory to the end of a list in the file"),
    "take": ("file", "take the first value out of the list in the file"),
    "lock": ("file", "wait until nobody else has locked the file, then lock it"),
    "unlock": ("file", "let others lock the file again"),
    "wait": ("semaphore", "take 1 from the semaphore, or wait while it is 0"),
    "signal": ("semaphore", "add 1 to the semaphore, or wake a process that waits"),
    "work": ("", "be busy for one turn"),
}


class Killed(Exception):
    pass


class MemoryDisk:
    """Keeps the files in memory, for when the team's file service is not loaded."""

    place = "memory"

    def __init__(self) -> None:
        self.files: dict[str, str] = {}

    def names(self) -> list[str]:
        return sorted(self.files)

    def read(self, name: str) -> str:
        if name not in self.files:
            raise ValueError(f"{name} does not exist.")
        return self.files[name]

    def write(self, name: str, text: str) -> None:
        self.files[name] = text

    def delete(self, name: str) -> None:
        self.files.pop(name, None)


def number(text: Any) -> Optional[int]:
    try:
        return int(str(text).strip())
    except ValueError:
        return None


def short(text: str, most: int = 40) -> str:
    text = " / ".join(str(text).splitlines()) or "(empty)"
    return text if len(text) <= most else text[:most - 1] + "…"


def check_name(name: str) -> str:
    name = name.strip()
    if not name or "/" in name or " " in name:
        raise ValueError("Use a name without spaces or slashes, such as a.txt.")
    return name


def parse(program: str) -> list[tuple[str, str]]:
    """Read a program. Instructions are on separate lines, or separated by ;"""
    result = []
    for line in program.replace(";", "\n").splitlines():
        word, _, rest = line.split("#")[0].strip().partition(" ")
        word, rest = word.lower(), rest.strip()
        if not word:
            continue
        if word not in INSTRUCTIONS:
            raise ValueError(f'"{word}" is not an instruction. Use: {", ".join(INSTRUCTIONS)}.')
        needs = INSTRUCTIONS[word][0]
        if needs and not rest:
            raise ValueError(f'"{word}" needs a {needs} after it, for example: {word} '
                             + {"file": "a.txt", "value": "5", "semaphore": "s"}[needs])
        if not needs and rest:
            raise ValueError(f'"{word}" stands alone. Remove "{rest}".')
        if needs in ("file", "semaphore"):
            check_name(rest)
        result.append((word, rest))
    if not result:
        raise ValueError("Write at least one instruction, for example: read a.txt")
    return result


@dataclass(frozen=True)
class Event:
    number: int
    who: str
    text: str
    kind: str


@dataclass(eq=False)
class Process:
    pid: int
    program: list[tuple[str, str]]
    repeat: int
    state: str = READY
    stopped: bool = False               # the user stopped it; it keeps its locks
    line: int = 0                       # the instruction that comes next
    round: int = 1
    memory: Optional[str] = None
    waits_for: str = ""
    waits_since: int = 0                # how many instructions were done when it began to wait
    thread: int = 0
    seen: dict[str, int] = field(default_factory=dict)      # file: the version it knows
    origin: str = ""                    # the file that the memory came from
    added: Optional[int] = 0            # what was added since then, None if not a number
    end: str = ""                       # set when it must end: the reason
    has_turn: bool = False
    app: Optional[int] = None           # its number in the scheduler, if there is one
    on_cpu: bool = False                # the scheduler has it; it comes back for its next instruction
    careful: bool = False               # in this round, the OS locks the files that it uses
    protected: set[str] = field(default_factory=set)        # files that the OS locked for it

    @property
    def name(self) -> str:
        return f"P{self.pid}"

    @property
    def ended(self) -> bool:
        return self.state in ENDED

    @property
    def shown_state(self) -> str:
        return STOPPED if self.stopped and self.state == READY else self.state

    @property
    def next(self) -> str:
        return "" if self.ended else " ".join(self.program[self.line]).strip()

    @property
    def text(self) -> str:
        return "\n".join(" ".join(step).strip() for step in self.program)


class Sandbox:
    def __init__(self, disk: Any = None, cpu: Any = None):
        if threading.current_thread() is threading.main_thread():
            gc.collect()        # Tkinter ends the program if a closed window is deleted by one of our threads
        self.disk = disk or MemoryDisk()
        self.cpu = cpu
        self.lock = threading.RLock()
        self.changed = threading.Condition(self.lock)
        self.processes: list[Process] = []
        self.files: dict[str, str] = {}             # what every file says, as far as we know
        self.expected: dict[str, Optional[int]] = {}    # what it should say if no work was lost
        self.version: dict[str, int] = {}
        self.writer: dict[str, str] = {}
        self.holder: dict[str, Process] = {}
        self.semaphores: dict[str, int] = {}
        self.waiting: dict[tuple[str, str], list[Process]] = {}
        self.events: deque[Event] = deque(maxlen=3000)
        self.count = 0
        self.done = 0                               # instructions that got the CPU
        self.lost = self.deadlocks = self.crashes = self.other = 0
        self.random_order = False
        self.recover = False                        # the OS ends a process to break a deadlock
        self.protect = False                        # the OS locks files for processes that do not do it
        self.prevent = False                        # the OS takes all locks of a round first, in one order
        self.ended_by_os = ""                       # who was ended to break the last deadlock
        self.first_files: dict[str, str] = {}       # to run the same processes again
        self.first_semaphores: dict[str, int] = {}
        self._came: deque[Process] = deque()        # back from the scheduler. Adding never waits
        self._somebody_came = threading.Event()
        self.closed = False
        self._queue: list[Process] = []
        self._cpu: Optional[Process] = None
        self._next_pid = 1
        self.refresh()
        if not self.files:
            for name in ("a.txt", "b.txt"):
                self._save(name, "0", "")

    # ------------------------------------------------------------- report ---
    def log(self, who: str, text: str, kind: str = INFO) -> None:
        with self.lock:
            self.count += 1
            self.events.append(Event(self.count, who, text, kind))

    def set_option(self, name: str, on: bool) -> None:
        """The user changes a setting. It also counts for processes that are stuck already."""
        if name not in SETTINGS:
            raise ValueError(f"There is no setting {name}.")
        with self.lock:
            setattr(self, name, bool(on))
            self.log("You", f'turned "{SETTINGS[name]}" {"on" if on else "off"}', USER)
            if self.recover:
                self._break_deadlock()

    def _break_deadlock(self) -> None:
        """End the newest process of every circle: it has done the least work."""
        circle = self.cycle()
        while circle:
            victim = max(circle, key=lambda p: p.pid)
            self.log("OS", f"ends {victim.name} to break the deadlock, because it is the newest", GOOD)
            self.ended_by_os = victim.name
            self._end(victim)
            circle = self.cycle()

    def alive(self) -> list[Process]:
        return [p for p in self.processes if not p.ended]

    def get(self, pid: int) -> Process:
        for process in self.processes:
            if process.pid == pid:
                return process
        raise ValueError(f"There is no process {pid}.")

    def holds(self, process: Process) -> list[str]:
        return [name for name, owner in self.holder.items() if owner is process]

    def cycle(self) -> list[Process]:
        """The processes that wait for each other in a circle, if there are any."""
        with self.lock:
            for start in self.alive():
                path, process = [], start
                while process is not None and process not in path:
                    path.append(process)
                    process = self.holder.get(process.waits_for[5:]) if process.waits_for[:5] == "lock " else None
                if process is not None:
                    return path[path.index(process):]
            return []

    def starving(self) -> Optional[Process]:
        """The process that waited longest, if the others did a lot of work in that time."""
        with self.lock:
            alive = self.alive()
            blocked = [p for p in alive if p.state == BLOCKED]
            first = min(blocked, key=lambda p: p.waits_since, default=None)
            return first if first and self.done - first.waits_since >= LONG_WAIT * len(alive) else None

    def verdict(self) -> tuple[str, str]:
        """What the user should know now, and its kind."""
        with self.lock:
            circle, alive = self.cycle(), self.alive()
            if circle:
                path = " → ".join(p.name for p in circle + circle[:1])
                return (f"DEADLOCK: {path}. Each one waits for a file that the next one has locked. "
                        "Kill one of them, or turn on End deadlocks."), BAD
            if alive and all(p.state == BLOCKED for p in alive):
                return ("STUCK: every process waits, and nobody is left to wake them. "
                        "Kill them, or change a semaphore."), BAD
            wrong = [f"{name} says {short(self.files[name], 14)} but should say {value}"
                     for name, value in self.expected.items()
                     if value is not None and name in self.files and number(self.files[name]) != value]
            if wrong:
                return (f"RACE CONDITION. WORK WAS LOST: {', '.join(wrong)}. "
                        "A process changed a file while another one was still using the old text."), BAD
            counts = [f"{n} {one if n == 1 else more}" for n, one, more in (
                (self.lost, "time work was overwritten", "times work was overwritten"),
                (self.crashes, "crashed", "crashed"), (self.other, "mistake", "mistakes")) if n]
            if counts:
                return "Problems so far: " + ", ".join(counts) + ". See the red lines in What happened.", BAD
            hungry = self.starving()
            if hungry:
                return (f"STARVATION: {hungry.name} still waits for {hungry.waits_for.split()[1]}, while the others did "
                        f"{self.done - hungry.waits_since} instructions. They go on, but it gets no turn."), BAD
            if not self.processes:
                return "Create some processes, then press Run. Try to break it.", INFO
            if not self.done:
                return "Ready. Press Run, or One step to go slowly.", INFO
            if self.deadlocks:
                return (f"DEADLOCK SOLVED: the OS ended {self.ended_by_os or 'a process'}, so the others could "
                        f"continue. Its work was not done. This happened {self.deadlocks} time"
                        f"{'s' if self.deadlocks > 1 else ''}."), WAIT
            return ("No race condition and no deadlock so far." if alive
                    else "All processes ended. No race condition and no deadlock."), GOOD

    # -------------------------------------------------------------- files ---
    def refresh(self) -> None:
        """Look at the disk again, because files can also be changed in the terminal."""
        with self.lock:
            names = self.disk.names()
            for name in [name for name in self.files if name not in names]:
                self._forget(name)
            for name in names:
                self._load(name)

    def _forget(self, name: str) -> None:
        for table in (self.files, self.expected, self.writer):
            table.pop(name, None)
        self.version[name] = self.version.get(name, 0) + 1

    def _load(self, name: str) -> str:
        text = self.disk.read(name)
        if self.files.get(name) != text:            # somebody outside the sandbox changed it
            self._changed(name, text, "somebody in the terminal")
            self.expected[name] = number(text)
        return text

    def _changed(self, name: str, text: str, who: str) -> None:
        self.files[name] = text
        self.version[name] = self.version.get(name, 0) + 1
        self.writer[name] = who

    def _save(self, name: str, text: str, who: str) -> None:
        self.disk.write(name, text)
        self._changed(name, text, who)
        if who in ("", "you"):
            self.expected[name] = number(text)

    def set_file(self, name: str, text: str) -> None:
        """The user creates or changes a file. A lock does not stop the user."""
        name = check_name(name)
        with self.lock:
            self._save(name, text, "you")
            self.first_files[name] = text
            self.log("You", f"saved {name}: {short(text)}", USER)

    def delete_file(self, name: str) -> None:
        with self.lock:
            if name not in self.files:
                raise ValueError(f"{name} does not exist.")
            self.disk.delete(name)
            self._forget(name)
            self.log("You", f"deleted {name}", USER)

    def set_semaphore(self, name: str, value: int) -> None:
        name = check_name(name)
        if value < 0:
            raise ValueError("A semaphore cannot be less than 0.")
        with self.lock:
            self.semaphores[name] = self.first_semaphores[name] = value
            self.log("You", f"set semaphore {name} to {value}", USER)
            while self.semaphores[name] and self.waiting.get(("wait", name)):
                self.semaphores[name] -= 1
                self._wake("wait", name)

    # ---------------------------------------------------------- processes ---
    def create(self, program: str, repeat: int = 1, semaphores: Optional[dict[str, int]] = None) -> Process:
        """Start a process. ``semaphores`` are first values for semaphores that do not exist yet."""
        steps = parse(program)
        if repeat < 0:
            raise ValueError("A process cannot repeat fewer than 0 times. Use 0 for forever.")
        with self.changed:
            if self.closed:
                raise ValueError("The sandbox is closed.")
            if len(self.alive()) >= MOST_PROCESSES:
                raise ValueError(f"{MOST_PROCESSES} processes can exist at once. Kill one first.")
            process = Process(self._next_pid, steps, repeat)
            self._next_pid += 1
        if self.cpu is not None:            # the scheduler is never called while we hold our lock
            process.on_cpu = True
            process.app = self.cpu.start(self, process)     # it may refuse, for example at the app limit
        with self.changed:
            if not self.processes:
                self.first_files, self.first_semaphores = dict(self.files), dict(self.semaphores)
            for word, name in steps:
                if word in ("wait", "signal") and name not in self.semaphores:
                    self.semaphores[name] = self.first_semaphores[name] = (semaphores or {}).get(name, 1)
                    self.log("OS", f"made semaphore {name} with value {self.semaphores[name]}")
            self.processes.append(process)
            self.log("You", f"created {process.name}: {'; '.join(process.text.splitlines())}", USER)
            if process.app is None:
                self._queue.append(process)
            thread = threading.Thread(target=self._life, args=(process,), name=process.name, daemon=True)
            thread.start()
            return process

    def again(self) -> None:
        """Run the same processes again from the same files, for example with other settings."""
        with self.lock:
            programs = [(p.text, p.repeat) for p in self.processes]
            files, semaphores = dict(self.first_files), dict(self.first_semaphores)
        if not programs:
            raise ValueError("Create some processes first.")
        self.reset()
        with self.lock:
            for name, text in files.items():
                self._save(name, text, "you")
        for program, repeat in programs:
            self.create(program, repeat, semaphores)

    # ---- called by the scheduler's side. These two never wait for our lock for long.
    def came_back(self, process: Process) -> None:
        """The process had its time on a CPU, and may do its next instruction."""
        self._came.append(process)
        self._somebody_came.set()

    def app_ended(self, process: Process, reason: str) -> None:
        """Somebody ended the app from outside the sandbox."""
        with self.lock:
            if not process.ended:
                self.log("OS", f"ended {process.name}: {reason}", BAD)
                self._end(process, tell=False)

    def stop(self, pid: int, stopped: bool = True) -> None:
        with self.lock:
            process = self.get(pid)
            if not process.ended and process.stopped != stopped:
                process.stopped = stopped
                self.log("You", f"{'stopped' if stopped else 'continued'} {process.name}"
                         + (f". It still has locked {', '.join(self.holds(process))}"
                            if stopped and self.holds(process) else ""), USER)

    def kill(self, pid: int) -> None:
        with self.lock:
            process = self.get(pid)
            if not process.ended:
                self.log("You", f"killed {process.name}", USER)
                self._end(process)

    def _end(self, process: Process, tell: bool = True) -> None:
        """End a process that is not on the CPU, now."""
        for line in self.waiting.values():
            if process in line:
                line.remove(process)
        if process in self._queue:
            self._queue.remove(process)
        process.end = KILLED
        self._clean(process, KILLED, tell=tell)
        self.changed.notify_all()

    def _clean(self, process: Process, state: str, why: str = "", tell: bool = True) -> None:
        """What the OS does when a process ends: take back its locks."""
        process.on_cpu = False
        if process.app is not None and tell:
            self.cpu.end(process, state, why)
        process.state, process.waits_for, process.stopped = state, "", False
        for name in self.holds(process):
            if state == FINISHED:
                self.other += 1
            self.log("OS", f"unlocked {name}, because {process.name} ended without unlocking it",
                     BAD if state == FINISHED else GOOD)
            self._release(name)

    def clear_ended(self) -> None:
        with self.lock:
            self.processes = self.alive()

    def reset(self) -> None:
        """End every process and forget the problems. The files stay."""
        with self.lock:
            for process in self.alive():
                self._end(process)
            self.processes = []
            self.semaphores.clear()
            self.waiting.clear()
            self.events.clear()
            self.done = self.lost = self.deadlocks = self.crashes = self.other = 0
            self.ended_by_os = ""
            self._came.clear()
            self._next_pid = 1
            self.refresh()
            for name, text in self.files.items():
                self.expected[name] = number(text)

    def close(self) -> None:
        with self.lock:
            self.closed = True
            for process in self.alive():
                self._end(process)

    # --------------------------------------------------------- scheduling ---
    def step(self, pid: Optional[int] = None, patience: float = 1.0) -> bool:
        """Let one process do one instruction. False if nobody can run.

        With a ``pid``, the user picks the process. That also works for a stopped one.
        If the processes are still on their way through the scheduler, wait for one, but
        not longer than ``patience`` seconds.
        """
        end = time.monotonic() + patience
        while True:
            self._somebody_came.clear()
            with self.changed:
                self.changed.wait_for(lambda: self._cpu is None, 5)
                while self._came:
                    process = self._came.popleft()
                    if process.on_cpu and not process.ended:
                        process.on_cpu = False
                        self._queue.append(process)
                chosen = self._choose(pid)
                if chosen is not None:
                    self._queue.remove(chosen)
                    self._cpu = chosen
                    self.done += 1
                    chosen.state = RUNNING
                    self.changed.notify_all()
                    self.changed.wait_for(lambda: self._cpu is not chosen, 5)
                    return True
                coming = any(p.on_cpu and (p.pid == pid if pid else not p.stopped) for p in self.alive())
            left = end - time.monotonic()
            if not coming or left <= 0:
                return False
            self._somebody_came.wait(left)

    def _choose(self, pid: Optional[int]) -> Optional[Process]:
        if pid is None:
            possible = [p for p in self._queue if not p.stopped]
            return (random.choice(possible) if self.random_order else possible[0]) if possible else None
        process = self.get(pid)
        if process in self._queue:
            return process
        if process.on_cpu:
            return None
        raise ValueError(f"{process.name} is {process.state}" + (
            f": it waits for {process.waits_for.split()[1]}." if process.state == BLOCKED else "."))

    def _line_up(self, process: Process) -> None:
        """The process wants to go on. With the scheduler, it first needs time on a CPU."""
        if process.app is None:
            self._queue.append(process)
        else:
            process.on_cpu = True
            self.cpu.run(process)

    def _get_cpu(self, process: Process) -> None:
        """This thread really sleeps here until the process gets the CPU."""
        while self._cpu is not process:
            if process.end:
                raise Killed
            self.changed.wait()

    def _leave_cpu(self, process: Process) -> None:
        if self._cpu is process:
            self._cpu = None
            self.changed.notify_all()

    def _life(self, process: Process) -> None:
        """The thread of one process."""
        process.thread = threading.get_native_id()
        first = True
        try:
            while process.repeat == FOREVER or process.round <= process.repeat:
                for line, (word, rest) in enumerate(process.program):
                    with self.changed:
                        process.line = line
                        if not process.has_turn:
                            if not first:
                                process.state = READY
                                self._line_up(process)
                                self._leave_cpu(process)
                            self._get_cpu(process)
                        first = process.has_turn = False
                        self._lock_for(process, line, word, rest)
                        getattr(self, f"_do_{word}")(process, rest)
                        if line == len(process.program) - 1:
                            self._unlock_for(process)
                process.round += 1
            with self.lock:
                process.round -= 1
                self.log(process.name, "finished")
                self._clean(process, FINISHED)
        except Killed:
            pass
        except Exception as error:
            with self.lock:
                self.crashes += 1
                self.log(process.name, f"crashed: {error}", BAD)
                self._clean(process, CRASHED, str(error))
        finally:
            with self.changed:
                self._leave_cpu(process)

    def _block(self, process: Process, word: str, name: str) -> None:
        """Sleep until another process hands over what this one waits for."""
        process.state, process.waits_for, process.waits_since = BLOCKED, f"{word} {name}", self.done
        self.waiting.setdefault((word, name), []).append(process)
        circle = self.cycle() if word == "lock" else []
        if circle:
            self.deadlocks += 1
            path = " → ".join(p.name for p in circle + circle[:1])
            self.log("OS", f"found a deadlock: {path}", BAD)
            if self.recover:
                self._break_deadlock()
        self._leave_cpu(process)
        self._get_cpu(process)
        process.has_turn = True             # it goes on with its next instruction

    def _wake(self, word: str, name: str) -> Optional[Process]:
        """Hand over to the process that waited longest."""
        line = self.waiting.get((word, name))
        if not line:
            return None
        process = line.pop(0)
        process.state, process.waits_for = READY, ""
        self._line_up(process)
        self.log(process.name, f"wakes up: it now has {'locked ' if word == 'lock' else ''}{name}", GOOD)
        return process

    def _release(self, name: str) -> None:
        del self.holder[name]
        process = self._wake("lock", name)
        if process:
            self.holder[name] = process

    # ---------------------------------------- what the OS does by itself ---
    def _uses(self, word: str, rest: str) -> bool:
        return word in ("read", "write", "check", "put", "take") or (word == "add" and rest in self.files)

    def _lock_for(self, process: Process, line: int, word: str, rest: str) -> None:
        """Take locks for a process, if the settings say so.

        The settings count from the start of a round: a lock that comes after the reading is too late.
        """
        asks = [name for step, name in process.program if step == "lock"]
        if line == 0:
            process.careful = self.protect and not asks
            if self.prevent:
                # Everybody takes locks in the same order (A to Z), so a circle is impossible.
                files = asks or [name for step, name in process.program if process.careful and self._uses(step, name)]
                for name in sorted(set(files)):
                    self._lock_one(process, name)
        if process.careful and self._uses(word, rest):
            self._lock_one(process, rest)

    def _lock_one(self, process: Process, name: str) -> None:
        if self.holder.get(name) is not process:
            self._do_lock(process, name)
            process.has_turn = False        # after waiting, the turn is used for the instruction itself
            process.protected.add(name)

    def _unlock_for(self, process: Process) -> None:
        for name in sorted(process.protected):
            if self.holder.get(name) is process:
                self.log(process.name, f"unlocked {name}")
                self._release(name)
        process.protected.clear()

    # ------------------------------------------------------- instructions ---
    def _memory(self, process: Process) -> str:
        if process.memory is None:
            raise ValueError("its memory is empty. It must read, set or take something first.")
        return process.memory

    def _do_read(self, process: Process, name: str) -> None:
        text = self._load(name)
        process.memory, process.origin, process.added = text, name, 0
        process.seen[name] = self.version[name]
        self.log(process.name, f"read {name}: {short(text)}")

    def _do_set(self, process: Process, value: str) -> None:
        process.memory, process.origin, process.added = value, "", 0
        self.log(process.name, f"has {short(value)} in its memory")

    def _do_add(self, process: Process, value: str) -> None:
        memory, source = self._memory(process), ""
        if number(value) is None and value in self.files:
            source, value = f" from {value}", self._load(value)
        a, b = number(memory), number(value)
        if a is not None and b is not None:
            process.memory = str(a + b)
            process.added = None if process.added is None else process.added + b
            self.log(process.name, f"calculated {a} + {b} = {a + b}{source}")
        else:
            process.memory = f"{memory.rstrip()}\n{value}" if memory.strip() else value
            process.added = None
            self.log(process.name, f'added "{short(value)}" to its memory{source}')

    def _do_write(self, process: Process, name: str) -> None:
        text = self._memory(process)
        if name in self.files:
            self._load(name)
        stale = name in process.seen and process.seen[name] != self.version.get(name, 0)
        other, old, should = self.writer.get(name, ""), self.files.get(name), self.expected.get(name)
        guard = self.holder.get(name)
        self._save(name, text, process.name)
        process.seen[name] = self.version[name]
        if process.origin == name and process.added is not None and should is not None:
            self.expected[name] = should + process.added
        else:
            self.expected[name] = number(text)
        process.origin, process.added = name, 0
        if stale and other != process.name:
            self.lost += 1
            self.log(process.name, f"wrote {short(text)} to {name}, over {short(old or '')} from {other or 'before'}. "
                     f"{process.name} had read the file before that, so that work is lost", BAD)
        else:
            self.log(process.name, f"wrote {name}: {short(text)}")
        if guard is not None and guard is not process:
            self.other += 1
            self.log("OS", f"{name} was locked by {guard.name}, but {process.name} wrote to it without asking. "
                     "A lock only works if every process uses it", BAD)

    def _do_check(self, process: Process, name: str) -> None:
        text = self._load(name)
        if name not in process.seen:
            raise ValueError(f"it must read {name} before it can check it.")
        if process.seen[name] != self.version[name]:
            self.other += 1
            self.log(process.name, f"checked {name}: it now says {short(text)}. "
                     f"{self.writer.get(name) or 'Somebody'} changed it while {process.name} was using it", BAD)
        else:
            self.log(process.name, f"checked {name}: it did not change")

    def _do_put(self, process: Process, name: str) -> None:
        value = self._memory(process)
        old = self._load(name) if name in self.disk.names() else ""
        self._save(name, f"{old} {' '.join(value.split())}".strip(), process.name)
        self.expected[name] = None
        self.log(process.name, f"put {short(value)} in {name}: {short(self.files[name])}")

    def _do_take(self, process: Process, name: str) -> None:
        values = self._load(name).split()
        if not values:
            self.other += 1
            process.memory = None
            self.log(process.name, f"tried to take a value from {name}, but it is empty", BAD)
            return
        process.memory, process.origin, process.added = values[0], "", 0
        self._save(name, " ".join(values[1:]), process.name)
        self.expected[name] = None
        self.log(process.name, f"took {values[0]} from {name}")

    def _do_lock(self, process: Process, name: str) -> None:
        owner = self.holder.get(name)
        if owner is process and name in process.protected:
            process.protected.discard(name)     # the OS already took it. Now the process looks after it
            self.log(process.name, f"already has {name} locked")
            return
        if owner is None:
            self.holder[name] = process
            self.log(process.name, f"locked {name}")
            return
        self.log(process.name, f"waits: {'it has already locked' if owner is process else owner.name + ' has locked'}"
                 f" {name}", WAIT)
        self._block(process, "lock", name)

    def _do_unlock(self, process: Process, name: str) -> None:
        if self.holder.get(name) is not process:
            raise ValueError(f"it tried to unlock {name}, but it had not locked it.")
        self.log(process.name, f"unlocked {name}")
        self._release(name)

    def _do_wait(self, process: Process, name: str) -> None:
        if self.semaphores.get(name, 0) > 0:
            self.semaphores[name] -= 1
            self.log(process.name, f"passed semaphore {name}, which is now {self.semaphores[name]}")
            return
        self.log(process.name, f"waits: semaphore {name} is 0", WAIT)
        self._block(process, "wait", name)

    def _do_signal(self, process: Process, name: str) -> None:
        if self.waiting.get(("wait", name)):
            self.log(process.name, f"signaled {name}")
            self._wake("wait", name)
        else:
            self.semaphores[name] = self.semaphores.get(name, 0) + 1
            self.log(process.name, f"signaled {name}, which is now {self.semaphores[name]}")

    def _do_work(self, process: Process, _: str) -> None:
        self.log(process.name, "is busy")
