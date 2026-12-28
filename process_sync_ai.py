"""Process synchronization and the AI monitor for Team OS.

Part 1, locks:     apps take turns using shared things (a mutex with a fair queue).
Part 2, deadlocks: a wait-for graph finds apps that wait for each other in a circle,
                   and one of them is stopped so that the others can finish.
Part 3, sandbox:   the processes that the user makes in the Process Sync window are apps
                   of the real scheduler. Nothing is scripted: see process_sync/sandbox.py.
Part 4, AI:        an Isolation Forest (scikit-learn) learns normal behaviour and
                   reports users who behave very differently.

Rule used everywhere: our own lock only protects our own tables, for a few lines.
The kernel, the security service and the log are always called after releasing it,
so this file can never be part of a real deadlock with another module.

    python3 -m gui gui --services team_services
"""
from __future__ import annotations

import atexit
import queue
import threading
import time
from collections import deque
from dataclasses import dataclass, field

try:
    import cpu_scheduling_ipc as kernel
except Exception:                     # the scheduler is missing: this file still loads
    kernel = None

# Limits. Every table and every wait in this file has one.
MAX_LOCKS = 64                        # locks in use at the same time
MAX_WAITING = 50                      # apps in line for one lock
MAX_NAME = 40                         # letters in the name of a lock
LOCK_WAIT_SECONDS = 60.0              # longest wait for a lock
GRANT_SECONDS = 30.0                  # longest time to pick up a lock that was handed over
CHECK_SECONDS = 1.0                   # how often the watcher looks at all locks
AI_SECONDS = 3.0                      # how often the AI looks at every user
WINDOW = 60.0                         # the AI looks at the last minute
MAX_USERS = 50                        # users the AI follows at the same time
KEEP_APPS = 5                         # apps that a user keeps after a fork bomb
MAX_STOPS = 40                        # apps that the AI may stop in one check (the limit per user)
ALERT_SECONDS = 60.0                  # shortest time between two reports about one user

TICK_SECONDS = 0.02                   # one tick of the scheduler


# ---------------------------------------------------------------- kernel calls
def _kernel(function, *args, **kwargs):
    """Call the scheduler. A problem there never crashes this module: it returns None."""
    try:
        return getattr(kernel, function)(*args, **kwargs)
    except Exception:
        return None


def _log(text, level="info", owner=None):
    """Write in the system log. With an owner, only that user and the admins can read it."""
    _kernel("logEvent", text, level, owner)


def _wake(pids):
    for pid in pids:
        _kernel("wakeProcess", pid, retryStep=True)


def _stop_app(pid, reason):
    """Stop an app. True if the scheduler accepted it."""
    monitor.own_stops.append(pid)     # the AI must not blame the user for this
    try:
        return kernel.killProcess(pid, reason) is not False
    except Exception:
        return False


# ---------------------------------------------------------------- locks
@dataclass
class App:
    """What we remember about a running app that uses locks."""
    pid: int
    name: str
    process: object
    priority: int = 0                 # its own priority: 0 is the most urgent, 8 is low
    held: set = field(default_factory=set)
    waits_for: str | None = None      # the lock it is in line for
    since: float = 0.0                # when that wait began, or when the lock was handed over
    granted: str | None = None        # a lock it owns, but has not picked up yet

    def __str__(self):
        return f"{self.name} (app {self.pid})"


@dataclass
class Mutex:
    owner: int
    queue: deque = field(default_factory=deque)


class LockManager:
    def __init__(self):
        self.guard = threading.Lock()     # protects the tables below, only for a few lines
        self.locks: dict[str, Mutex] = {}
        self.apps: dict[int, App] = {}
        self.alarm = threading.Event()    # wakes the watcher at once
        self.seen: set[frozenset] = set()         # deadlocks that are in the log already
        self.last_deadlock = None

    # Everything that starts with _ must be called while holding self.guard.
    def _app(self, process):
        app = self.apps.get(process.processId)
        if app is None:
            app = self.apps[process.processId] = App(process.processId, process.processName, process)
            app.priority = getattr(process, "priority", None) or 0
        return app

    def _forget_if_idle(self, app):
        if not app.held and app.waits_for is None:
            self.apps.pop(app.pid, None)

    def _give(self, name, app):
        self.locks[name].owner = app.pid
        app.held.add(name)
        app.waits_for, app.granted, app.since = None, name, time.monotonic()

    def _release(self, name, app):
        """Give the lock to the first app in line. Returns the apps to wake."""
        app.held.discard(name)
        if app.granted == name:
            app.granted = None
        mutex = self.locks[name]
        if mutex.queue:
            following = self.apps[mutex.queue.popleft()]
            self._give(name, following)
            return [following.pid]
        del self.locks[name]              # a free lock takes no memory
        return []

    def _leave(self, app):
        """Release everything that an app has, and take it out of every line."""
        wake = []
        if app.waits_for is not None:
            self.locks[app.waits_for].queue.remove(app.pid)
            app.waits_for = None
        for name in list(app.held):
            wake += self._release(name, app)
        self.apps.pop(app.pid, None)
        return wake

    def _cycle(self, pid):
        """Follow the wait-for graph from one app. Returns the circle, or [].

        An app waits for one lock, and a lock has one owner, so every app has at most
        one arrow. Following the arrows is enough: O(number of apps), no full search.
        """
        path = []
        while pid is not None and pid not in path:
            path.append(pid)
            app = self.apps.get(pid)
            pid = self.locks[app.waits_for].owner if app and app.waits_for else None
        return path[path.index(pid):] if pid is not None else []

    # ---- the two steps that apps use
    def lock(self, process, arguments):
        name = _lock_name(arguments)
        circle, result = [], "done"
        with self.guard:
            mutex = self.locks.get(name)
            known = self.apps.get(process.processId)
            if mutex is not None and mutex.owner == process.processId:
                if known.granted != name:
                    raise ValueError(f"This app already has the lock on {name}.")
                known.granted = None      # it was handed to us while we waited
            elif mutex is None:
                if len(self.locks) >= MAX_LOCKS:
                    raise RuntimeError(f"Too many locks are in use (the limit is {MAX_LOCKS}).")
                known = self._app(process)
                self.locks[name] = Mutex(process.processId)
                known.held.add(name)
            else:
                if known is not None and known.waits_for == name:
                    return "wait"         # woken for another reason: keep our place in line
                if len(mutex.queue) >= MAX_WAITING:
                    raise RuntimeError(f"Too many apps are waiting for {name} (the limit is {MAX_WAITING}).")
                known = self._app(process)
                mutex.queue.append(known.pid)
                known.waits_for, known.since = name, time.monotonic()
                circle, result = self._cycle(known.pid), "wait"
        if circle:                        # stopping an app is the watcher's job, not this CPU's
            self.alarm.set()
        return result

    def unlock(self, process, arguments):
        name = _lock_name(arguments)
        with self.guard:
            mutex = self.locks.get(name)
            if mutex is None or mutex.owner != process.processId:
                raise ValueError(f"This app cannot unlock {name}, because it does not have that lock.")
            app = self.apps[process.processId]
            wake = self._release(name, app)
            self._forget_if_idle(app)
        _wake(wake)
        return "done"

    def ended(self, pid):
        """An app finished or was stopped: nobody may keep waiting for it."""
        with self.guard:
            app = self.apps.get(pid)
            wake = self._leave(app) if app else []
        _wake(wake)

    # ---- the watcher (background thread)
    def check(self):
        """Repair and time out waits, then break every deadlock."""
        now = time.monotonic()
        wake, too_long = [], []
        with self.guard:
            for app in list(self.apps.values()):
                if app.pid not in self.apps:
                    continue
                if _has_ended(app.process):
                    wake += self._leave(app)
                elif app.waits_for and now - app.since > LOCK_WAIT_SECONDS:
                    too_long.append((app.pid, app.waits_for))
                elif app.granted and now - app.since > GRANT_SECONDS:
                    wake += self._release(app.granted, app)
                    self._forget_if_idle(app)
                elif app.granted and now - app.since > CHECK_SECONDS:
                    wake.append(app.pid)          # in case the first wake-up came too early
        _wake(wake)
        for pid, name in too_long:
            # Not continued without the lock: then two apps could change the data together.
            self._stop(pid, f"Stopped after waiting {LOCK_WAIT_SECONDS:.0f} seconds for {name}")
        self._break_deadlocks()

    def _stop(self, pid, reason):
        """(Called without the guard.) Stop an app, and free its locks in any case."""
        if _stop_app(pid, reason):
            self.ended(pid)
            return True
        return False

    def find_deadlocks(self):
        circles, checked = [], set()
        with self.guard:
            for pid in self.apps:
                if pid not in checked:
                    circle = self._cycle(pid)
                    if circle and not checked.intersection(circle):
                        circles.append([self.apps[p] for p in circle])
                        checked.update(circle)
                    checked.add(pid)
        return circles

    def _break_deadlocks(self):
        current = set()
        for circle in self.find_deadlocks():
            key = frozenset(app.pid for app in circle)
            current.add(key)
            if key not in self.seen:
                _log("Deadlock found: " + ", and ".join(
                    f"{app} waits for {app.waits_for}, which {circle[(i + 1) % len(circle)]} has"
                    for i, app in enumerate(circle)) + ". None of them can continue.", "warning")
            victim = choose_victim(circle)
            others = " and ".join(str(app) for app in circle if app is not victim)
            if self._stop(victim.pid, f"Stopped to break a deadlock with {others}"):
                text = f"{victim} was stopped, so {others} can continue"
                self.last_deadlock = (time.strftime("%H:%M:%S"), text)
                _log(f"Deadlock solved: {text}. "
                     "It was chosen because it has the lowest priority, or is the newest.")
            else:
                _log(f"Could not stop {victim}. Trying again in a moment.", "warning")
        self.seen = current

    def snapshot(self):
        with self.guard:
            rows = []
            for name, mutex in self.locks.items():
                circle = self._cycle(mutex.owner)
                rows.append({"lock": name, "used_by": str(self.apps[mutex.owner]),
                             "waiting": ", ".join(str(self.apps[pid]) for pid in mutex.queue) or "Nobody",
                             "situation": "Deadlock" if circle else "In use"})
            return rows


def _lock_name(arguments):
    name = str(arguments[0]).strip() if arguments else ""
    if not name or len(name) > MAX_NAME:
        raise ValueError(f"A lock needs a name of 1 to {MAX_NAME} letters.")
    return name


def _has_ended(process):
    state = str(getattr(process, "state", "")).lower()
    return any(word in state for word in ("terminated", "killed", "finished", "dead", "zombie"))


def choose_victim(circle):
    """The app that is stopped: lowest priority (highest number) first, then the youngest.

    The youngest has the highest pid, and it lost the least work.
    """
    return max(circle, key=lambda app: (app.priority, app.pid))


# ---------------------------------------------------------------- sandbox processes on the scheduler
class SandboxApps:
    """Makes every process of the sandbox a real app of the operating system.

    Its program is "cpu, sandbox" in a loop: time on a CPU, then one instruction of the user.
    The scheduler decides who gets a CPU first, so it also decides in which order the
    processes come back. The sandbox calls us while it holds its own lock, so the calls to the
    scheduler are put in a queue, and one background thread makes them.
    """

    def __init__(self):
        self.guard = threading.Lock()
        self.table = {}                   # pid: (sandbox, process)
        self.early = set()                # came back before start() knew the pid
        self.jobs = queue.Queue()

    # ---- called by the sandbox
    def start(self, sandbox, process):
        username, session_id = _console.username, _console.session_id
        kernel.kernel.start()
        # Guests may not register anything with the security part, so their apps have no session.
        pid = kernel.kernel.createProcess(f"Sandbox {process.name}", ownerId=username, programText="cpu:1, sandbox:turn",
                                          sessionId=None if _console.role == "guest" else session_id)
        with self.guard:
            self.table[pid] = (sandbox, process)
            came = pid in self.early
            self.early.discard(pid)
        if came:
            sandbox.came_back(process)
        return pid

    def run(self, process):
        self.jobs.put((self._run, process.app))

    def end(self, process, state, why):
        self.jobs.put((self._finish, process.app) if state == "finished" else
                      (self._kill, process.app, why or "ended in the sandbox"))

    # ---- called by the scheduler
    def turn(self, process, arguments):
        """The step after the CPU time. The app waits here until the sandbox lets it go on."""
        with self.guard:
            known = self.table.get(process.processId)
            if known is None:
                self.early.add(process.processId)
        if known:
            known[0].came_back(known[1])
        return "wait"

    def ended(self, process):
        with self.guard:
            known = self.table.pop(process.processId, None)
            self.early.discard(process.processId)
        if known:
            self.jobs.put((known[0].app_ended, known[1], process.killReason or "the app ended"))

    # ---- the background thread
    @staticmethod
    def _run(pid):
        app = kernel.kernel.getProcess(pid)
        app.stepIndex = -1                # jump back to the first step, like the end of a loop
        kernel.wakeProcess(pid)

    @staticmethod
    def _finish(pid):
        kernel.wakeProcess(pid)           # there is no step after this one, so the app finishes

    @staticmethod
    def _kill(pid, why):
        kernel.killProcess(pid, why)

    def work(self):
        while not _stopping.is_set():
            try:
                job, *values = self.jobs.get(timeout=1)
            except queue.Empty:
                continue
            try:
                job(*values)
            except Exception:             # the app ended a moment earlier: there is nothing left to do
                pass


def sandbox_cpu():
    """What the sandbox needs to run on the scheduler, or None if there is no scheduler."""
    ready = _started and kernel is not None and not _not_connected and hasattr(kernel, "kernel")
    return sandbox_apps if ready and getattr(kernel, "security", None) is _security else None


# ---------------------------------------------------------------- AI monitor
FEATURES = [          # (what it is, in words for the log)
    "started {} apps in the last minute",
    "has {} apps running at the same time",
    "used {}% of the processors",
    "was refused permission {} times in the last minute",
    "had {} failed sign-ins in the last minute",
    "had {} apps stopped in the last minute",
]
STARTS, RUNNING, SHARE, DENIED, SIGN_INS, STOPS = range(6)
# One forest for each kind of behaviour. A tree picks its numbers at random, so in one big forest
# five normal numbers would hide the one that is extreme (we measured this: it missed most attacks).
KINDS = [(STARTS, RUNNING), (DENIED, SIGN_INS), (STARTS, STOPS)]
SIGN_IN_EVENTS = {"LOGIN_FAILED", "LOGIN_BLOCKED_LOCKED", "ACCOUNT_LOCKED"}


def normal_behaviour(rows=1200, seed=7):
    """Made-up examples of normal use, to start with: quiet users, busy users and a few mistakes.

    The real behaviour of our users is added later (AIMonitor.learned).
    """
    import numpy as np
    random = np.random.default_rng(seed)
    starts = np.minimum(random.poisson(random.uniform(0, 20, rows)), 30)
    running = np.minimum(random.poisson(random.uniform(0, 8, rows)), 14)
    share = np.where(running > 0, random.uniform(0, 100, rows), 0)
    denied = np.minimum(random.poisson(random.uniform(0, 1.0, rows)), 4)
    sign_ins = np.minimum(random.poisson(random.uniform(0, 0.7, rows)), 3)
    stops = np.minimum(random.poisson(random.uniform(0, 2.0, rows)), 6)
    return np.column_stack([starts, running, share, denied, sign_ins, stops]).astype(float)


class Detector:
    """Isolation Forests: many random trees cut the data until each point is alone.

    Unusual points are alone after a few cuts, so a short path means "abnormal". It learns
    from normal behaviour only: nobody has to give it examples of attacks.
    """

    def __init__(self, live=()):
        import numpy as np
        from sklearn.ensemble import IsolationForest
        rows = normal_behaviour()
        self.highest = rows.max(axis=0)
        self.highest[SHARE] = 100         # using a free processor completely is never wrong
        if len(live):
            rows = np.vstack([rows, np.array(live, dtype=float)])
        self.examples = len(rows)
        self.forests = [(list(kind), IsolationForest(n_estimators=60, contamination=0.02, random_state=7)
                         .fit(rows[:, kind])) for kind in KINDS]

    def judge(self, row):
        """(abnormal, reasons). It needs both a forest's opinion and a reason we can explain."""
        beyond = {i for i, value in enumerate(row) if value > self.highest[i]}
        if not beyond:                    # the usual case, and it costs nothing
            return False, []
        unusual = set()
        for kind, forest in self.forests:
            if beyond.intersection(kind) and forest.predict([[row[i] for i in kind]])[0] == -1:
                unusual |= beyond.intersection(kind)
        return bool(unusual), sorted(unusual)

    def explain(self, row, unusual):
        return " and ".join(f"{FEATURES[i].format(round(row[i]))} (normal is up to {self.highest[i]:.0f})"
                            for i in unusual)


class Activity:
    """What one user did in the last minute. Only the AI thread uses it."""

    def __init__(self):
        self.starts, self.denied = deque(maxlen=1000), deque(maxlen=1000)
        self.sign_ins, self.stops = deque(maxlen=1000), deque(maxlen=1000)
        self.shares = deque(maxlen=10)    # processor share, averaged over 30 seconds
        self.running = 0
        self.early = 0                    # apps that left the status before we heard that they ended
        self.ticks = 0.0                  # processor time of this user's apps at the last check
        self.session_id = None
        self.flagged = False
        self.reported = -ALERT_SECONDS
        self.result = "Normal"

    def row(self, now):
        for times in (self.starts, self.denied, self.sign_ins, self.stops):
            while times and times[0] < now - WINDOW:
                times.popleft()
        share = 100 * sum(self.shares) / len(self.shares) if self.shares else 0.0
        return [len(self.starts), self.running, share, len(self.denied), len(self.sign_ins), len(self.stops)]


class AIMonitor:
    def __init__(self):
        self.automatic = True
        self.model = "Starting"
        self.last_check = None
        self.has_security_events = False
        # Filled by other threads. Adding to a deque is one safe step, so nobody waits for the AI.
        self.events = deque(maxlen=5000)
        self.own_stops = deque(maxlen=500)
        # Used only by the AI thread.
        self.users: dict[str, Activity] = {}
        self.detector = None
        self.learned = deque(maxlen=400)
        self.new_rows, self.trained_at = 0, 0.0
        self.checked_at = time.monotonic()
        self.report = []                  # replaced as a whole, so panels can read it any time

    # ---- called by other modules, must be instant
    def security_event(self, event):
        kind = {"PERMISSION_DENIED": "denied"}.get(event.get("event_type")) or (
            "sign_in" if event.get("event_type") in SIGN_IN_EVENTS else None)
        if kind and event.get("username"):
            self.events.append((time.monotonic(), kind, event["username"], event.get("session_id")))

    def app_ended(self, process):
        """The sandbox has its own small limit, and trying things there is never suspicious."""
        if process.processId in sandbox_apps.table:
            return
        # A person who stops apps is only tidying up. Stops by the system are what can be suspicious.
        by_person = str(getattr(process, "killReason", "") or "").startswith("stopped by ")
        killed = getattr(process, "killed", False) and not by_person and process.processId not in self.own_stops
        self.events.append((time.monotonic(), "killed" if killed else "ended", str(process.ownerId),
                            getattr(process, "sessionId", None)))

    def stopped_all(self, name):
        """Someone pressed "Stop all my apps" (None: an admin, for everyone). Their apps get a clean start."""
        self.events.append((time.monotonic(), "stopped_all", name, None))

    # ---- the AI thread
    def _user(self, name):
        if name not in self.users:
            if len(self.users) >= MAX_USERS:
                quiet = min(self.users, key=lambda user: sum(self.users[user].row(time.monotonic())))
                del self.users[quiet]
            self.users[name] = Activity()
        return self.users[name]

    def train(self):
        try:
            self.detector = Detector(self.learned)
        except ImportError:
            self.model = "Off: scikit-learn is not installed"
            return False
        self.trained_at, self.new_rows = time.monotonic(), 0
        self.model = f"Ready, learned from {self.detector.examples} examples of normal use"
        return True

    def check(self):
        now = time.monotonic()
        ended, forgiven = {}, set()
        while self.events:
            when, kind, name, session_id = self.events.popleft()
            if kind == "stopped_all":
                forgiven.add(name)
                continue
            user = self._user(name)
            user.session_id = session_id or user.session_id
            if kind == "denied":
                user.denied.append(when)
            elif kind == "sign_in":
                user.sign_ins.append(when)
            else:
                ended[name] = ended.get(name, 0) + 1
                if kind == "killed":
                    user.stops.append(when)

        status = (_kernel("getSchedulerStatus") if kernel else None) or {}
        counts, ticks = dict(status.get("appsPerUser") or {}), status.get("cpuTicksPerUser") or {}
        for pid, owner in (status.get("appOwners") or {}).items():
            if pid in sandbox_apps.table and owner in counts:
                counts[owner] -= 1
        possible = max(1, len(status.get("cpus") or ())) * (now - self.checked_at) / TICK_SECONDS
        self.checked_at = now
        for name in (set(counts) | set(ended) | set(self.users)) - {"system"}:
            user, count = self._user(name), counts.get(name, 0)
            # Apps now = apps before + started - ended. So we also count apps that were very quick.
            change = count - user.running + ended.get(name, 0)
            user.starts.extend([now] * min(max(0, change + user.early), 1000))
            user.early, user.running = min(0, change), count
            # The total falls when an app ends, because it only includes apps that are alive.
            used = max(0.0, ticks.get(name, 0.0) - user.ticks)
            user.ticks = ticks.get(name, 0.0)
            user.shares.append(min(1.0, used / possible) if possible else 0.0)
            # After the count above, which still includes the apps that were just stopped. Otherwise they
            # count for a minute, and the next apps are stopped too. Failed sign-ins and refusals stay.
            if name in forgiven or None in forgiven:      # None: everyone
                user.starts.clear()
                user.stops.clear()

        report = []
        for name, user in list(self.users.items()):
            row = user.row(now)
            if not any(row) and not user.flagged:
                del self.users[name]          # nothing happened for a minute
                continue
            abnormal, unusual = self.detector.judge(row)
            if abnormal:
                user.result = self.detector.explain(row, unusual)
                self._react(name, user, unusual, now)
            else:
                if user.flagged:
                    _log(f"AI monitor: {name} is behaving normally again.", "info", name)
                user.result = "Normal"
                # Rows outside the normal range are never learned, so an attack cannot teach it.
                if all(value <= high for value, high in zip(row, self.detector.highest)):
                    self.learned.append(row)
                    self.new_rows += 1
            user.flagged = abnormal
            report.append({"user": name, "flagged": abnormal, "result": user.result,
                           "apps_started": row[STARTS], "failed_sign_ins": row[SIGN_INS], "refused": row[DENIED],
                           "processor_share": f"{row[SHARE]:.0f}%"})
        self.report = report
        self.last_check = time.strftime("%H:%M:%S")
        if self.new_rows >= 100 and now - self.trained_at > 300:
            self.train()

    def _react(self, name, user, unusual, now):
        """Tell what is wrong and, if allowed, act. The user is never locked or signed out."""
        new = not user.flagged or now - user.reported >= ALERT_SECONDS
        if new:
            user.reported = now
            _log(f"AI monitor: {name} looks suspicious. This user {user.result}."
                 + ("" if self.automatic else " Automatic actions are off, so nothing was done."), "warning", name)
        if not self.automatic:
            return
        if new:
            try:
                _security.sys_flag_suspicious_session(user.session_id, user.result, username=name,
                                                      lock_user=False, revoke_session=False)
            except Exception:
                _log(f"AI monitor: the security part could not be told about {name}.", "warning", name)
        if STARTS in unusual or RUNNING in unusual:
            stopped = self._stop_runaway(name)
            if stopped:
                _log(f"AI monitor: stopped {stopped} apps of {name} to keep the system fast.", "warning", name)

    @staticmethod
    def _stop_runaway(name):
        """Stop every app that another app started, and then the newest ones above the limit.

        Only stopping the newest is not enough: a fork bomb that is left alive copies itself again.
        New copies can appear while we work, so we look again until there are none left.
        """
        stopped = 0
        for _ in range(10):
            mine = apps_of(name, _kernel("getSchedulerStatus") or {})
            copies = [pid for pid in mine if _parent(pid) is not None]
            others = [pid for pid in mine if pid not in copies]
            targets = (copies + others[KEEP_APPS:])[:MAX_STOPS]
            if not targets:
                break
            stopped += sum(_stop_app(pid, "Stopped by the AI monitor, because too many apps were started")
                           for pid in targets)
            if _stopping.wait(TICK_SECONDS):      # an app that is on a CPU needs a moment to stop
                break
        return stopped


def apps_of(name, status):
    """The pids of a user's apps that are alive, oldest first. Not the processes in the sandbox."""
    return sorted(pid for pid, owner in (status.get("appOwners") or {}).items()
                  if owner == name and pid not in sandbox_apps.table)


def _parent(pid):
    """The app that started this app, or None if a person did."""
    try:
        return kernel.kernel.getProcess(pid).parentProcessId
    except Exception:
        return None


# ---------------------------------------------------------------- background threads
locks, sandbox_apps, monitor = LockManager(), SandboxApps(), AIMonitor()
_console = _security = None
_not_connected = ""                   # why the scheduler did not accept our steps, if so
_stopping = threading.Event()
_started = False


def _watch_locks():
    """Sleeps until an app starts a circle of waiting, or one second has passed."""
    while not _stopping.is_set():
        locks.alarm.wait(CHECK_SECONDS)
        locks.alarm.clear()
        try:
            locks.check()
        except Exception as error:
            _log(f"The lock watcher had a problem and continues. {error}", "warning")


def _watch_users():
    """Trains the model here, because loading scikit-learn takes a moment. The window never waits."""
    try:
        if not monitor.train():
            return
    except Exception as error:
        monitor.model = f"Off: the model could not be trained. {error}"
        return
    broken = False
    while not _stopping.wait(AI_SECONDS):
        try:
            monitor.check()
            broken = False
        except Exception as error:
            if not broken:                # say it once, not every three seconds
                _log(f"The AI monitor had a problem and continues. {error}", "warning")
            broken = True


def _app_ended(process):
    locks.ended(process.processId)
    monitor.app_ended(process)            # before the next line, which forgets the sandbox process
    sandbox_apps.ended(process)


def _stopped_all(name):
    monitor.stopped_all(name)


def _stop():
    _stopping.set()
    locks.alarm.set()


# ---------------------------------------------------------------- buttons and panels
def _role(session_id):
    """Check the session with the security part, and return the role."""
    lookup = getattr(_security, "sys_get_current_role", None)
    if lookup:
        return lookup(session_id=session_id)
    user = _security.sys_get_current_user(session_id=session_id)
    return user.get("role") if isinstance(user, dict) else getattr(user, "role", None)


def sys_automatic_actions(session_id: str, setting: str = "on") -> str:
    """Choose whether the AI may act by itself, or only report. For admins."""
    if _role(session_id) != "admin":
        raise PermissionError("Only an admin can change this setting.")
    if setting.strip().lower() not in ("on", "off"):
        raise ValueError("Choose on or off.")
    monitor.automatic = setting.strip().lower() == "on"
    return ("The AI monitor may now stop runaway apps and report suspicious users by itself." if monitor.automatic
            else "The AI monitor now only writes what it sees in the log. It does not act.")


def _signed_in(session_id):
    """Panels refresh all the time. Asking the security part would keep an idle session alive for ever."""
    if session_id is None or session_id != getattr(_console, "session_id", None):
        raise PermissionError("Please sign in first.")


def locks_panel(session_id):
    """Which app uses each lock, and who is waiting for it."""
    _signed_in(session_id)
    rows = locks.snapshot() or [{"lock": "No locks in use", "used_by": "", "waiting": "", "situation": "Free"}]
    if locks.last_deadlock:
        when, text = locks.last_deadlock
        rows.append({"lock": "Last deadlock", "used_by": "", "waiting": "", "situation": f"Solved at {when}. {text}"})
    return rows


def ai_panel(session_id):
    """What the AI monitor knows, and what it thinks of each user."""
    _signed_in(session_id)
    admin = _console.role == "admin"
    choice = "off" if monitor.automatic else "on"
    switch = {"item": "Automatic actions", "result": "On" if monitor.automatic else "Off, it only reports"}
    if admin:
        switch["_actions"] = [[f"Turn {choice}", "automatic_actions", {"setting": choice}]]
    sees = [name for name, there in (("the scheduler", kernel is not None),
                                     ("the security events", monitor.has_security_events)) if there]
    rows = [{"item": "AI model", "result": monitor.model}, switch,
            {"item": "Last check", "result": monitor.last_check or "Not yet"},
            {"item": "Watches", "result": " and ".join(sees) or "Nothing yet: the other parts are not loaded"}]
    for user in monitor.report:
        if admin or user["user"] == _console.username:     # others' behaviour is private
            rows.append({"item": f"User {user['user']}", "result": ("Suspicious: " if user["flagged"] else "")
                         + user["result"], **{key: user[key] for key in (
                             "apps_started", "failed_sign_ins", "refused", "processor_share")}})
    return rows


def ai_line(session_id):
    """The AI monitor in one line, for the sandbox window: (text, suspicious)."""
    _signed_in(session_id)
    for user in monitor.report:
        if user["user"] == _console.username:
            return (f"{_console.username} looks suspicious: {user['result']}" if user["flagged"]
                    else f"{_console.username} behaves normally"), user["flagged"]
    return monitor.model, False


def _connect():
    """Give the scheduler our steps and apps. Not hidden if it fails: without this, no lock works."""
    for kind, handler in (("lock", locks.lock), ("unlock", locks.unlock), ("sandbox", sandbox_apps.turn)):
        kernel.registerStepHandler(kind, handler)
    kernel.addTerminationListener(_app_ended)
    if hasattr(kernel, "addStopAllListener"):
        kernel.addStopAllListener(_stopped_all)


def register(console):
    """Connect everything to the console, the scheduler and the security part."""
    global _console, _security, _started, _not_connected
    if _started and console is _console:      # named twice on the command line
        return
    _console, _security = console, console.security

    # Everything of this part is in the Process Sync window. Only a window with live panels gets
    # these two as well, together with the command that the switch in the AI panel needs.
    if hasattr(console, "registerPanel"):
        console.registerPanel("Locks", locks_panel)
        console.registerPanel("AI monitor", ai_panel)
        console.register("automatic_actions", sys_automatic_actions, admin_only=True)
        if hasattr(console, "describe"):
            console.describe("automatic_actions", "AI automatic actions", "Settings", sys_automatic_actions.__doc__,
                             choices={"setting": ["on", "off"]})

    if _started:
        return
    _started = True
    if kernel is not None:
        try:
            _connect()
        except Exception as error:        # the window still opens, and the buttons tell the reason
            _not_connected = str(error)
    # The same events as in the security log. Reading the log itself needs an admin's session, and
    # a refused read is logged as a refusal, so the monitor would create its own evidence.
    subscribe = getattr(getattr(_security, "service", None), "subscribe_events", None)
    if subscribe:
        subscribe(monitor.security_event)
        monitor.has_security_events = True
    atexit.register(_stop)
    threading.Thread(target=sandbox_apps.work, name="SandboxApps", daemon=True).start()
    threading.Thread(target=_watch_locks, name="LockWatcher", daemon=True).start()
    threading.Thread(target=_watch_users, name="AIMonitor", daemon=True).start()
