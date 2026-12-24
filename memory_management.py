"""Memory management for the team OS (Habiba).

Load it with:  python3 -m gui gui --services team_services   (it is listed in team_services.py)

What is in this file
  * MemoryManager: 1024 KB of memory, first / best / worst fit, who holds which block, fragmentation.
  * The "mem" step for apps ("mem:alloc:200", "mem:free:200"): done, wait, or a clear error.
  * Clean-up when an app ends, apps for the launcher, three buttons and two dashboard panels.

Rules we follow
  * The scheduler's one kernel thread runs every app's steps, so nothing here sleeps or waits for a long time.
  * The manager never calls the kernel while holding its own lock. Each method collects "notes"
    (log lines, wake-ups) inside the lock and sends them after the lock is released.
  * Every wait has a timeout and every resource has a limit (see the constants).
  * Everything from the kernel and the console is optional, so this file also imports and works alone.
"""
import functools
import itertools
import threading
import time
from dataclasses import dataclass

try:
    import cpu_scheduling_ipc as kernel
except ImportError:
    kernel = None


# ---------------------------------------------------------------- limits
TOTAL_KB = 1024              # size of the simulated memory
WAIT_TIMEOUT_S = 30.0        # an app waits at most this long for memory
IDLE_WAKE_S = 60.0           # the watchdog never sleeps longer than this
MAX_WAITERS = 50             # longest allowed waiting line
MAX_BLOCKS_PER_APP = 16      # most memory blocks one app may hold
MAX_MAP_ROWS = 60            # most rows shown in a panel
HOG_KB = 600                 # size of one "Memory hog"
MAX_FILL_APPS = 8            # most apps "Fill the memory" starts
FILL_COOLDOWN_S = 5.0        # least time between two "Fill the memory" clicks

# Names shown to the user for each method
ALGORITHMS = {"first_fit": "First fit", "best_fit": "Best fit", "worst_fit": "Worst fit"}


class MemoryProblem(ValueError):
    """A problem explained in plain words (safe to show to any user)."""


@dataclass
class Block:
    """One piece of memory: a used block, or a free gap when pid is None."""
    start: int
    size: int
    pid: object = None
    seq: int = 0             # allocation order, so "free 200" gives back the newest 200 KB block


@dataclass
class Waiter:
    """An app waiting in line for memory."""
    pid: int
    name: str
    size: int
    deadline: float


# ============================================================ the manager
class MemoryManager:
    """Contiguous (variable-size) allocation.

    Why contiguous and not paging: it is the scheme from our lectures where first / best / worst fit and
    external fragmentation matter, and the memory map shows fragmentation directly. Paging would hide it.
    """

    def __init__(self, total_kb=TOTAL_KB, algorithm="first_fit", notify=None, wait_timeout=WAIT_TIMEOUT_S):
        # Settings and shared state. One lock protects all of it.
        self.total = total_kb
        self.algorithm = algorithm
        self.wait_timeout = wait_timeout
        self._notify = notify                       # called with notes, never while the lock is held
        self._cond = threading.Condition(threading.Lock())
        self._blocks = [Block(0, total_kb)]         # covers all memory, in address order
        self._names = {}                            # pid -> "Memory hog #18"
        self._owners = {}                           # pid -> user who started the app
        self._queue = []                            # waiting requests, oldest first
        self._grants = {}                           # pid -> sizes reserved for it, not yet collected
        self._seq = itertools.count(1)
        self._thread = None
        self._stop = False

    # ------------------------------------------------ public operations
    def alloc(self, pid, name, size, owner=None):
        """Reserve `size` KB for the app. Returns "done" or "wait"."""
        notes = []
        with self._cond:
            self._names[pid], self._owners[pid] = name, owner
            if self._claim_grant_locked(pid, size):
                result = "done"                     # the memory was reserved while the app waited
            elif any(w.pid == pid for w in self._queue):
                result = "wait"                     # already in line
            else:
                self._check_request_locked(pid, size)
                if self._try_alloc_locked(pid, size):
                    result = "done"
                else:
                    # No room now: join the waiting line (the line has a size limit)
                    if len(self._queue) >= MAX_WAITERS:
                        raise MemoryProblem("too many apps are already waiting for memory, try again in a moment")
                    self._queue.append(Waiter(pid, name, size, time.monotonic() + self.wait_timeout))
                    notes.append(("log", self._waiting_text_locked(name, size), "info", owner))
                    self._ensure_watchdog_locked()
                    self._cond.notify_all()
                    result = "wait"
        self._emit(notes)
        return result

    def free(self, pid, name, size=None):
        """Give back one block of `size` KB, or everything when size is None."""
        notes = []
        with self._cond:
            mine = [b for b in self._blocks if b.pid == pid]
            if size is None:
                chosen = mine
            else:
                same = [b for b in mine if b.size == size]
                if not same:
                    raise MemoryProblem("it has no %d KB block to give back" % size)
                chosen = [max(same, key=lambda b: b.seq)]
            if not chosen:
                raise MemoryProblem("it holds no memory to give back")
            released = sum(b.size for b in chosen)
            for b in chosen:
                b.pid = None
            self._coalesce_locked()
            self._serve_waiters_locked(notes)
        self._emit(notes)
        return released

    def release_all(self, pid):
        """The app ended or was stopped: leave the line and free everything it holds. Safe to repeat."""
        notes = []
        with self._cond:
            self._queue = [w for w in self._queue if w.pid != pid]
            self._grants.pop(pid, None)
            released = 0
            for b in self._blocks:
                if b.pid == pid:
                    released += b.size
                    b.pid = None
            name, owner = self._names.pop(pid, None), self._owners.pop(pid, None)
            if released:
                self._coalesce_locked()
                notes.append(("log", "%s ended and gave back %d KB" % (name or "An app", released), "info", owner))
                self._serve_waiters_locked(notes)
        self._emit(notes)
        return released

    def compact(self):
        """Move every used block to the start, so the free gaps become one. Returns (free KB, apps resumed)."""
        notes = []
        with self._cond:
            used = [b for b in self._blocks if b.pid is not None]
            end = 0
            for b in used:
                b.start = end
                end += b.size
            self._blocks = used
            if end < self.total:
                self._blocks.append(Block(end, self.total - end))
            waiting_before = len(self._queue)
            self._serve_waiters_locked(notes)
            resumed = waiting_before - len(self._queue)
            notes.append(("log", "Memory was compacted: %d KB free in one piece" % (self.total - end), "info", None))
        self._emit(notes)
        return self.total - end, resumed

    def set_algorithm(self, text):
        """Admin picked a new method. Accepts 'Best fit', 'best_fit', 'best-fit'."""
        key = str(text).strip().lower().replace("-", "_").replace(" ", "_")
        if key not in ALGORITHMS:
            raise MemoryProblem("choose First fit, Best fit or Worst fit")
        notes = []
        with self._cond:
            self.algorithm = key
            notes.append(("log", "Memory method is now %s" % ALGORITHMS[key], "info", None))
        self._emit(notes)
        return ALGORITHMS[key]

    def snapshot(self):
        """A quick copy of the state for panels. Fragmentation is worked out here."""
        with self._cond:
            blocks = [(b.start, b.size, b.pid, self._names.get(b.pid), self._owners.get(b.pid)) for b in self._blocks]
            waiting = [(w.pid, w.name, w.size, self._owners.get(w.pid)) for w in self._queue]
            method = ALGORITHMS[self.algorithm]
        gaps = [size for (_, size, pid, _, _) in blocks if pid is None]
        free, largest = sum(gaps), max(gaps, default=0)
        return {"total": self.total, "used": self.total - free, "free": free, "largest_free": largest,
                "gaps": len(gaps), "fragmentation": 0 if free == 0 else round(100 * (1 - largest / free)),
                "method": method, "blocks": blocks, "waiting": waiting}

    def shutdown(self):
        """Stop the watchdog thread (used by tests)."""
        with self._cond:
            self._stop = True
            self._cond.notify_all()

    # ----------------------------------------- helpers (lock already held)
    def _check_request_locked(self, pid, size):
        """Refuse requests that can never succeed, with a plain reason."""
        if size > self.total:
            raise MemoryProblem("it asked for %d KB but the whole memory is only %d KB" % (size, self.total))
        mine = [b.size for b in self._blocks if b.pid == pid]
        if sum(mine) + size > self.total:
            raise MemoryProblem("it already holds %d KB and asked for %d KB more, which can never fit in %d KB"
                                % (sum(mine), size, self.total))
        if len(mine) >= MAX_BLOCKS_PER_APP:
            raise MemoryProblem("it already holds %d memory blocks, the most one app may have" % MAX_BLOCKS_PER_APP)

    def _find_hole_locked(self, size):
        """Choose a free gap for `size` KB with the current method."""
        chosen = None
        for i, b in enumerate(self._blocks):
            if b.pid is not None or b.size < size:
                continue
            if self.algorithm == "first_fit":
                return i                                        # First fit: the first gap big enough
            if chosen is None:
                chosen = i
            elif self.algorithm == "best_fit" and b.size < self._blocks[chosen].size:
                chosen = i                                      # Best fit: the smallest gap big enough
            elif self.algorithm == "worst_fit" and b.size > self._blocks[chosen].size:
                chosen = i                                      # Worst fit: the biggest gap
        return chosen

    def _try_alloc_locked(self, pid, size):
        """Cut a new block out of the chosen gap. False if no gap is big enough."""
        i = self._find_hole_locked(size)
        if i is None:
            return False
        gap = self._blocks[i]
        new = Block(gap.start, size, pid, next(self._seq))
        if gap.size == size:
            self._blocks[i] = new
        else:
            gap.start += size
            gap.size -= size
            self._blocks.insert(i, new)
        return True

    def _coalesce_locked(self):
        """Join neighbouring free gaps into one."""
        merged = []
        for b in self._blocks:
            if merged and merged[-1].pid is None and b.pid is None:
                merged[-1].size += b.size
            else:
                merged.append(b)
        self._blocks = merged

    def _claim_grant_locked(self, pid, size):
        """Collect memory that was reserved for this app while it waited."""
        sizes = self._grants.get(pid, [])
        if size in sizes:
            sizes.remove(size)
            if not sizes:
                del self._grants[pid]
            return True
        return False

    def _serve_waiters_locked(self, notes):
        """Oldest first: reserve memory for every waiting app that fits now.

        The memory is reserved at once (a "grant"), so nobody can take it before the app retries its step.
        The wake-up is only noted here. It is sent after the lock is released.
        """
        for w in list(self._queue):
            if self._try_alloc_locked(w.pid, w.size):
                self._queue.remove(w)
                self._grants.setdefault(w.pid, []).append(w.size)
                notes.append(("log", "%s got its %d KB and can continue" % (w.name, w.size), "info", self._owners.get(w.pid)))
                notes.append(("wake", w.pid, True, None))

    def _waiting_text_locked(self, name, size):
        """The plain-English line shown in "What's happening" when an app has to wait."""
        free = sum(b.size for b in self._blocks if b.pid is None)
        largest = max((b.size for b in self._blocks if b.pid is None), default=0)
        if free >= size:
            return "%s is waiting: needs %d KB, %d KB is free but split into small gaps (largest %d KB)" % (
                name, size, free, largest)
        return "%s is waiting: needs %d KB, only %d KB free" % (name, size, free)

    # --------------------------------------------- watchdog (timeouts)
    def _ensure_watchdog_locked(self):
        """Start the single timer thread if it is not running."""
        if self._thread is None or not self._thread.is_alive():
            self._stop = False
            self._thread = threading.Thread(target=self._watch, name="memory-watchdog", daemon=True)
            self._thread.start()

    def _watch(self):
        """Sleep until the next deadline (no polling), end the waits that ran out, repeat."""
        while True:
            with self._cond:
                if self._stop:
                    return
                now = time.monotonic()
                notes = self._expire_locked(now)
                if not notes:
                    soonest = min((w.deadline for w in self._queue), default=None)
                    wait = IDLE_WAKE_S if soonest is None else min(IDLE_WAKE_S, max(0.01, soonest - now))
                    self._cond.wait(wait)
            self._emit(notes)

    def _expire_locked(self, now):
        """Give up on apps that waited too long: they get an error and carry on."""
        notes = []
        free = sum(b.size for b in self._blocks if b.pid is None)
        for w in list(self._queue):
            if now >= w.deadline:
                self._queue.remove(w)
                notes.append(("log", "%s gave up waiting for %d KB after %g seconds" % (w.name, w.size, self.wait_timeout),
                              "warning", self._owners.get(w.pid)))
                notes.append(("wake", w.pid, False, "it waited %g seconds for %d KB but only %d KB stayed free"
                              % (self.wait_timeout, w.size, free)))
        return notes

    def _emit(self, notes):
        """Send the notes to the kernel. Always called after the lock is released."""
        if notes and self._notify is not None:
            try:
                self._notify(notes)
            except Exception:
                pass                                            # a logging problem must never stop memory


# ================================================ kernel side (optional)
def _log(text, level="info", owner=None):
    """Write a line to the kernel's event list ("What's happening"). Never raises."""
    if kernel is None or not hasattr(kernel, "logEvent"):
        return
    try:
        kernel.logEvent(text, level, owner)
    except Exception:
        pass


def _wake(pid, retry, error):
    """Wake a waiting app: retry its step, or end the wait with an error message."""
    if kernel is None or not hasattr(kernel, "wakeProcess"):
        return
    try:
        kernel.wakeProcess(pid, retryStep=retry, errorMessage=error)
    except Exception as problem:
        _log("Could not wake app #%s: %s" % (pid, problem), "warning")


def _dispatch(notes):
    """Runs after the manager's lock is released, so it may call the kernel."""
    for note in notes:
        if note[0] == "log":
            _log(note[1], note[2], note[3])
        elif note[0] == "wake":
            _wake(note[1], note[2], note[3])


manager = MemoryManager(notify=_dispatch)              # the one shared memory manager


def _app_name(process):
    return "%s #%s" % (getattr(process, "processName", None) or "App", process.processId)


def _parse_amount(text):
    """Turn '200' or '200kb' into 200."""
    text = str(text).strip().lower().replace("kb", "").strip()
    if not text.isdigit() or int(text) <= 0:
        raise MemoryProblem("a memory step needs a whole number of KB, like mem:alloc:200")
    return int(text)


def handle_mem_step(process, words):
    """The scheduler calls this for every "mem:..." step. words is ["alloc", "200"] or ["free", "200"]."""
    try:
        words = list(words)
        kind = words[0].strip().lower() if words else ""
        if kind == "alloc":                                     # mem:alloc:<KB> -> "done" or "wait"
            if len(words) < 2:
                raise MemoryProblem("mem:alloc needs an amount, like mem:alloc:200")
            return manager.alloc(process.processId, _app_name(process), _parse_amount(words[1]),
                                 getattr(process, "ownerId", None))
        if kind == "free":                                      # mem:free:<KB> or mem:free:all
            all_of_it = len(words) < 2 or str(words[1]).strip().lower() == "all"
            manager.free(process.processId, _app_name(process), None if all_of_it else _parse_amount(words[1]))
            return "done"
        raise MemoryProblem("unknown memory step, use mem:alloc:<KB> or mem:free:<KB>")
    except MemoryProblem:
        raise
    except Exception as problem:
        raise MemoryProblem("the memory step could not run (%s)" % problem)


def on_process_end(process):
    """Termination listener. The kernel may call it twice for one app, and that is safe."""
    try:
        manager.release_all(process.processId)
    except Exception:
        pass


# ============================================ buttons and panels
def _safe(function):
    """Show an unexpected problem as one plain line. functools.wraps keeps the real parameter names,
    because the console reads them (it looks for session_id) to build the button."""
    @functools.wraps(function)
    def wrapper(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except (MemoryProblem, PermissionError):
            raise
        except Exception as problem:
            if type(problem).__name__ in ("PermissionDeniedError", "AuthenticationError", "AccountLockedError"):
                raise                                           # security's own clear messages
            raise MemoryProblem("Memory could not do that (%s)." % problem)
    return wrapper


def _kb(n):
    return "%d KB" % n


class MemoryService:
    """The commands and panels of one console. Each console gets its own, with its own security."""

    def __init__(self, console):
        self.console = console
        self._fill_lock = threading.Lock()
        self._last_fill = 0.0

    def _caller(self, session_id):
        """(username, is_admin) of a signed-in session. Raises if the session is not valid."""
        security = self.console.security
        user = security.sys_get_current_user(session_id=session_id)
        if isinstance(user, dict):
            return user.get("username"), str(user.get("role", "")).strip().lower() == "admin"
        role = getattr(security, "sys_get_current_role", None)
        return user, role is not None and str(role(session_id=session_id)).strip().lower() == "admin"

    def _require_admin(self, session_id):
        security = self.console.security
        require = getattr(security, "sys_require_role", None)
        if require is not None:
            require(session_id, "admin")
        elif not self._caller(session_id)[1]:
            raise PermissionError("Administrator access required.")

    def _holder(self, name, owner, me, is_admin):
        """Who holds a block, as shown to this user. Other people's apps are private."""
        if name is None:
            return "Free", False
        if is_admin or owner == me:
            return name, True
        return "Another user's app", False

    @_safe
    def memStatus(self, session_id):
        """Show used and free memory, fragmentation and who holds memory."""
        me, is_admin = self._caller(session_id)
        s = manager.snapshot()
        lines = ["Memory: %s used, %s free of %s (%s)." % (_kb(s["used"]), _kb(s["free"]), _kb(s["total"]), s["method"]),
                 "Largest free gap: %s in %d gap(s). Fragmentation: %d%%." % (_kb(s["largest_free"]), s["gaps"], s["fragmentation"])]
        for start, size, pid, name, owner in s["blocks"][:MAX_MAP_ROWS]:
            lines.append("  %4d - %4d KB   %-24s %s" % (start, start + size - 1, self._holder(name, owner, me, is_admin)[0], _kb(size)))
        for pid, name, size, owner in s["waiting"][:MAX_MAP_ROWS]:
            lines.append("  Waiting: %-22s needs %s" % (self._holder(name, owner, me, is_admin)[0], _kb(size)))
        return "\n".join(lines)

    @_safe
    def memSetMethod(self, session_id, method: str):
        """Choose how a free gap is picked: First fit, Best fit or Worst fit."""
        self._require_admin(session_id)
        return "Memory method is now %s." % manager.set_algorithm(method)

    @_safe
    def memCompact(self, session_id):
        """Join all free gaps into one big gap."""
        self._require_admin(session_id)
        free, resumed = manager.compact()
        return "Memory compacted: %s free in one piece." % _kb(free) + (
            " %d waiting app(s) can continue." % resumed if resumed else "")

    @_safe
    def memFill(self, session_id):
        """Start enough Memory hog apps to use up all the memory."""
        self._caller(session_id)
        if kernel is None or not hasattr(kernel, "sysLaunch"):
            raise MemoryProblem("The scheduler is not loaded, so apps cannot be started.")
        with self._fill_lock:                                   # ignore rapid repeated clicks
            now = time.monotonic()
            if now - self._last_fill < FILL_COOLDOWN_S:
                raise MemoryProblem("Memory is already being filled. Wait a few seconds and watch the Memory tab.")
            self._last_fill = now
        count = min(MAX_FILL_APPS, manager.snapshot()["free"] // HOG_KB + 4)       # so that some must wait
        return kernel.sysLaunch(session_id, "Memory hog", count) + " Some wait for memory, then continue as others finish."

    @_safe
    def memoryPanel(self, session_id):
        """Panel "Memory": the numbers."""
        self._caller(session_id)
        s = manager.snapshot()
        return {"Total memory": _kb(s["total"]), "Used": "%s (%d%%)" % (_kb(s["used"]), round(100 * s["used"] / s["total"])),
                "Free": _kb(s["free"]), "Largest free gap": _kb(s["largest_free"]),
                "Fragmentation": "%d%%" % s["fragmentation"], "Method": s["method"], "Apps waiting": len(s["waiting"])}

    @_safe
    def mapPanel(self, session_id):
        """Panel "Memory map": one row per block and per waiting app, with a Stop button on your own apps."""
        me, is_admin = self._caller(session_id)
        s = manager.snapshot()
        can_stop = "kill" in self.console.commands
        rows = []
        for start, size, pid, name, owner in s["blocks"][:MAX_MAP_ROWS]:
            holder, stoppable = self._holder(name, owner, me, is_admin)
            row = {"Block": "%d - %d KB" % (start, start + size - 1), "Held by": holder, "Size": _kb(size)}
            if stoppable and can_stop:
                row["_actions"] = [["Stop", "kill", {"processId": pid}]]
            rows.append(row)
        for pid, name, size, owner in s["waiting"][:MAX_MAP_ROWS]:
            holder, stoppable = self._holder(name, owner, me, is_admin)
            row = {"Block": "Waiting", "Held by": holder, "Size": "needs " + _kb(size)}
            if stoppable and can_stop:
                row["_actions"] = [["Stop", "kill", {"processId": pid}]]
            rows.append(row)
        return rows[:MAX_MAP_ROWS]


# ------------------------------------------------------------- register
_hooked = False


def _try(step):
    """Run one setup step. A failure is logged and does not stop the others."""
    try:
        step()
    except Exception as problem:
        _log("Memory: one part could not start (%s)" % problem, "warning")


def _describe(console, name, title, group, about, choices=None, confirm=None):
    """Give a command its friendly title, group and help text, if this console supports it."""
    if hasattr(console, "describe"):
        _try(lambda: console.describe(name, title, group, about, choices, confirm))


def register(console):
    """Called by team_services. Every part is optional and guarded."""
    global _hooked
    service = MemoryService(console)

    # Tell the scheduler about the mem step, the clean-up and the apps
    if kernel is not None:
        _try(lambda: kernel.registerStepHandler("mem", handle_mem_step, "mem:alloc:<KB> or mem:free:<KB>"))
        _try(lambda: kernel.registerApp("Memory hog", "Grabs a lot of memory and holds it for a while",
                                        "mem:alloc:600, cpu:20, mem:free:600"))
        _try(lambda: kernel.registerApp("Forgetful app", "Takes memory and never gives it back. The system cleans up when it ends.",
                                        "mem:alloc:150, cpu:8"))
        if not _hooked:                                         # register() may run more than once in tests
            _try(lambda: kernel.addTerminationListener(on_process_end))
            _hooked = True

    # The commands (they become buttons)
    _try(lambda: console.register("memstatus", service.memStatus))
    _try(lambda: console.register("memmethod", service.memSetMethod, admin_only=True))
    _try(lambda: console.register("memcompact", service.memCompact, admin_only=True))
    _try(lambda: console.register("memfill", service.memFill))

    # Titles, groups and help for the buttons
    _describe(console, "memstatus", "Memory status", "Memory", "Used and free memory, fragmentation and who holds memory.")
    _describe(console, "memmethod", "Memory method", "Settings", "Where new apps get memory: the first gap that fits, "
              "the smallest gap that fits, or the biggest gap.", {"method": list(ALGORITHMS.values())})
    _describe(console, "memcompact", "Compact memory", "Settings",
              "Slides all apps together so the free gaps join into one big gap.")
    _describe(console, "memfill", "Fill the memory", "Try to break it",
              "Starts several memory-hungry apps. Some have to wait for memory, then continue.", None,
              "Start several memory-hungry apps? Some will wait for memory, then continue. Nothing is harmed.")

    # The dashboard panels
    if hasattr(console, "registerPanel"):
        _try(lambda: console.registerPanel("Memory", service.memoryPanel))
        _try(lambda: console.registerPanel("Memory map", service.mapPanel))

    _log("Memory manager ready: %d KB, %s" % (TOTAL_KB, ALGORITHMS[manager.algorithm]))


if __name__ == "__main__":
    # A small demo that needs no scheduler: three apps compete for memory.
    demo = MemoryManager(wait_timeout=5, notify=lambda notes: [print("  ", n[1] if n[0] == "log" else "wake app #%s" % n[1]) for n in notes])
    for app in (1, 2, 3):
        print("app", app, "asks for 600 KB ->", demo.alloc(app, "App #%d" % app, 600))
    print("free memory:", demo.snapshot()["free"], "KB; waiting:", len(demo.snapshot()["waiting"]))
    demo.release_all(1)
    print("app 2 retries ->", demo.alloc(2, "App #2", 600))
    demo.shutdown()
