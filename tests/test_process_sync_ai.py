"""process_sync_ai.py on a small stand-in for the scheduler that follows the team's contract."""
import itertools
import os
import tempfile
import threading
import time
import unittest
from collections import deque
from types import SimpleNamespace

_TEMP = tempfile.TemporaryDirectory()
os.environ.setdefault("OS_SECURITY_DB", os.path.join(_TEMP.name, "security.db"))   # never the real accounts

import process_sync_ai as sync_ai  # noqa: E402
from gui.core import Console  # noqa: E402
from gui.demo import DemoSecurity  # noqa: E402
from process_sync.sandbox import Sandbox  # noqa: E402

REAL_KERNEL = sync_ai.kernel         # Layan's scheduler, if its file is here

TICK = 0.01
TRANSFER = "lock:accountA, cpu:2, lock:accountB, cpu:2, unlock:accountB, unlock:accountA"
TRANSFER_BACK = "lock:accountB, cpu:2, lock:accountA, cpu:2, unlock:accountA, unlock:accountB"
ADD = "read a.txt; add 5; write a.txt"
A_THEN_B = "lock a.txt; lock b.txt; read b.txt; add 1; write b.txt; unlock b.txt; unlock a.txt"
B_THEN_A = "lock b.txt; lock a.txt; read a.txt; add 1; write a.txt; unlock a.txt; unlock b.txt"


class SchedulerError(Exception):
    pass


class FakeKernel:
    """Layan's interface. Real threads as processors. A wake-up for an app that is not waiting yet is lost, on purpose."""

    def __init__(self, cpus=2, preempt=True):
        self.guard, self.work = threading.Lock(), threading.Condition()
        self.handlers, self.listeners, self.apps, self.log = {}, [], {}, []
        self.processes, self.ready, self.errors = {}, deque(), []
        self.kernel = self            # as in the scheduler: the module has the kernel inside
        self.ids, self.preempt, self.stopped = itertools.count(1), preempt, False
        self.on_cpu, self.limit = [None] * cpus, 40
        for number in range(cpus):
            threading.Thread(target=self._cpu, args=(number,), daemon=True).start()

    def registerStepHandler(self, kind, handler):
        self.handlers[kind] = handler

    def addTerminationListener(self, listener):
        self.listeners.append(listener)

    def registerApp(self, name, description, program):
        self.apps[name] = program

    def logEvent(self, text, level="info", ownerId=None):
        self.log.append(text)

    def startApp(self, session_id, appName, priority=5):
        if appName not in self.apps:
            raise ValueError(f"There is no app called {appName}.")
        if sum(p.ownerId == "ann" for p in self.live()) >= self.limit:
            raise SchedulerError(f"You already have {self.limit} apps running. Close one first.")
        return self.run(self.apps[appName], appName, "ann", priority, session_id).processId

    def live(self):
        return [p for p in list(self.processes.values()) if p.state not in ("killed", "finished")]

    def run(self, program, name="App", owner="ann", priority=5, session="s", parent=None):
        process = SimpleNamespace(processId=next(self.ids), processName=name, ownerId=owner, sessionId=session,
                                  priority=priority, state="ready", at=0, killed=False,
                                  killReason=None, parentProcessId=parent, ticks=0.0, steps=[s.strip() for s in program.split(",")])
        self.processes[process.processId] = process
        self._ready(process)
        return process

    def _ready(self, process):
        with self.work:
            process.state = "ready"
            self.ready.append(process)
            self.work.notify()

    def wakeProcess(self, pid, retryStep=False, errorMessage=None):
        process = self.processes[pid]
        with self.guard:
            if process.state != "waiting":
                return False
            process.state = "waking"
        if not retryStep:
            process.at += 1
        self._ready(process)
        return True

    def killProcess(self, pid, reason):
        with self.guard:
            process = self.processes[pid]
            if process.state in ("killed", "finished"):
                return False
            process.state, process.killed, process.killReason = "killed", True, reason
        for listener in self.listeners:
            listener(process)
        return True

    def getSchedulerStatus(self):
        users, ticks = {}, {}
        for p in self.live():
            users[p.ownerId] = users.get(p.ownerId, 0) + 1
            ticks[p.ownerId] = ticks.get(p.ownerId, 0.0) + p.ticks
        return {"method": "Take turns (round robin), quantum 2", "mode": "Manual", "cpuBusyPercent": 50.0,
                "cpus": [f"#{p.processId} {p.processName}" if p else "idle" for p in list(self.on_cpu)],
                "running": sum(users.values()), "finished": 0, "contextSwitches": 0, "averageWait": None,
                "readyQueue": [p.processId for p in self.live() if p.state == "ready" and p not in self.on_cpu],
                "appsPerUser": users, "cpuTicksPerUser": ticks,
                "appOwners": {p.processId: p.ownerId for p in self.live()}, "decisions": ["12:00:00 Picked #999 Old app"]}

    def getProcess(self, pid):
        return self.processes[pid]

    def _cpu(self, number):
        while not self.stopped:
            with self.work:
                if not self.ready:
                    self.work.wait(0.2)
                process = self.ready.popleft() if self.ready else None
            while process is not None and process.state not in ("killed", "finished", "waiting"):
                self.on_cpu[number] = process
                if process.at >= len(process.steps):
                    process.state = "finished"
                    for listener in self.listeners:
                        listener(process)
                    break
                kind, _, rest = process.steps[process.at].partition(":")
                result = "done"
                if kind == "cpu":
                    time.sleep(int(rest) * TICK)
                    process.ticks += int(rest)
                else:
                    try:
                        result = self.handlers[kind](process, rest.split(":"))
                    except Exception as error:
                        self.errors.append(str(error))
                with self.guard:
                    if process.state == "killed":
                        break
                    if result == "wait":
                        process.state = "waiting"
                        break
                    process.at += 1
                if self.preempt:
                    self._ready(process)
                    break
            self.on_cpu[number] = None


class SecuritySpy(DemoSecurity):
    def __init__(self):
        super().__init__()
        self.flags, self.callbacks = [], []
        self.service = SimpleNamespace(subscribe_events=self.callbacks.append)

    def sys_flag_suspicious_session(self, session_id, reason, **options):
        self.flags.append((session_id, reason, options))

    def happens(self, event, user, times):
        for _ in range(times):
            for callback in self.callbacks:
                callback({"event_type": event, "username": user, "session_id": "s"})


def tearDownModule():
    """Leave the module as if it was never started, so that the next test file can start it on the real scheduler."""
    sync_ai._stop()
    sync_ai.kernel, sync_ai._started, sync_ai._not_connected = REAL_KERNEL, False, ""
    sync_ai._console = sync_ai._security = None
    sync_ai.locks, sync_ai.sandbox_apps = sync_ai.LockManager(), sync_ai.SandboxApps()
    sync_ai.monitor, sync_ai._stopping = sync_ai.AIMonitor(), threading.Event()


class Base(unittest.TestCase):
    cpus, preempt = 2, True

    def setUp(self):
        self.start(self.cpus, self.preempt)

    def start(self, cpus, preempt):
        """A fresh module state, on a fresh kernel."""
        self.kernel = sync_ai.kernel = FakeKernel(cpus, preempt)
        sync_ai.locks, sync_ai.sandbox_apps = sync_ai.LockManager(), sync_ai.SandboxApps()
        sync_ai.monitor, sync_ai._started = sync_ai.AIMonitor(), False
        sync_ai._stopping = threading.Event()
        self.saved_ai, sync_ai._watch_users = sync_ai._watch_users, lambda: None    # tests call check() themselves
        self.security = SecuritySpy()
        self.console = Console(self.security)
        sync_ai.register(self.console)
        self.console.invoke("login", {"username": "admin", "password": "demo"})

    def tearDown(self):
        sync_ai._watch_users = self.saved_ai
        sync_ai._stop()
        self.kernel.stopped = True

    def until(self, condition, seconds=8, message="It did not happen in time"):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if condition():
                return
            time.sleep(0.01)
        self.fail(f"{message}. Log: {self.kernel.log}")

    def all_ended(self):
        return all(p.state in ("killed", "finished") for p in list(self.kernel.processes.values()))

    def assertClean(self):
        self.assertEqual((sync_ai.locks.locks, sync_ai.locks.apps), ({}, {}))


class LockTests(Base):
    cpus = 4

    def test_only_one_app_at_a_time_and_nobody_is_forgotten(self):
        inside, most, order = [], [], []

        def enter(process, arguments):
            inside.append(process)
            most.append(len(inside))
            order.append(process.processId)
            return "done"

        def leave(process, arguments):
            inside.remove(process)
            return "done"
        self.kernel.handlers.update(enter=enter, leave=leave)
        for _ in range(40):
            self.kernel.run("lock:x, enter:x, cpu:1, leave:x, unlock:x")
        self.until(self.all_ended, 15)
        self.assertEqual((max(most), len(order), self.kernel.errors), (1, 40, []))
        self.assertClean()

    def test_the_line_is_first_come_first_served(self):
        lock, make = sync_ai.LockManager(), lambda pid: SimpleNamespace(processId=pid, processName="A", state="ready")
        apps = [make(i) for i in range(1, 5)]
        self.assertEqual([lock.lock(a, ["x"]) for a in apps], ["done", "wait", "wait", "wait"])
        for current, following in zip(apps, apps[1:]):
            lock.unlock(current, ["x"])
            self.assertEqual(lock.locks["x"].owner, following.processId)
            self.assertEqual(lock.lock(following, ["x"]), "done")

    def test_wrong_use_is_explained(self):
        self.kernel.run("unlock:x, lock:x, lock:x, unlock:x, lock:")
        self.until(self.all_ended)
        self.assertEqual(self.kernel.errors, [
            "This app cannot unlock x, because it does not have that lock.",
            "This app already has the lock on x.", "A lock needs a name of 1 to 40 letters."])
        self.assertClean()

    def test_another_app_cannot_unlock(self):
        self.kernel.run("lock:x, cpu:30, unlock:x")
        self.until(lambda: sync_ai.locks.locks)
        self.kernel.run("unlock:x")
        self.until(lambda: self.kernel.errors)
        self.assertIn("x", sync_ai.locks.locks)

    def test_an_app_that_ends_gives_back_its_locks(self):
        holder = self.kernel.run("lock:x, cpu:500, unlock:x")
        self.until(lambda: sync_ai.locks.locks)
        waiting = [self.kernel.run("lock:x, unlock:x") for _ in range(3)]
        self.until(lambda: all(p.state == "waiting" for p in waiting))
        self.kernel.killProcess(waiting[0].processId, "test")
        self.kernel.killProcess(holder.processId, "test")
        self.until(lambda: all(p.state == "finished" for p in waiting[1:]))
        self.assertClean()

    def test_limits(self):
        lock = sync_ai.LockManager()
        make = lambda pid: SimpleNamespace(processId=pid, processName="A", state="ready")
        for i in range(sync_ai.MAX_LOCKS):
            lock.lock(make(0), [f"l{i}"])
        with self.assertRaisesRegex(RuntimeError, "Too many locks"):
            lock.lock(make(1), ["another"])
        for i in range(sync_ai.MAX_WAITING):
            lock.lock(make(i + 1), ["l0"])
        with self.assertRaisesRegex(RuntimeError, "Too many apps"):
            lock.lock(make(999), ["l0"])

    def test_waiting_too_long_stops_the_app(self):
        self.addCleanup(setattr, sync_ai, "LOCK_WAIT_SECONDS", sync_ai.LOCK_WAIT_SECONDS)
        sync_ai.LOCK_WAIT_SECONDS = 0.5
        self.kernel.run("lock:x, cpu:300, unlock:x")
        self.until(lambda: sync_ai.locks.locks)
        late = self.kernel.run("lock:x, unlock:x")
        self.until(lambda: late.state == "killed")
        self.assertIn("Stopped after waiting", late.killReason)


class DeadlockTests(Base):
    def test_a_circle_of_three_is_solved_at_once(self):
        for a, b in ("xy", "yz", "zx"):
            self.kernel.run(f"lock:{a}, cpu:20, lock:{b}, unlock:{b}, unlock:{a}")
        self.until(self.all_ended, 3)
        self.assertEqual([p.state for p in self.kernel.processes.values()].count("killed"), 1)
        self.assertEqual(self.kernel.processes[3].state, "killed")      # same priority: the youngest
        self.assertClean()

    def test_the_least_important_app_is_the_victim(self):
        app = lambda pid, priority: sync_ai.App(pid, "A", None, priority)
        self.assertEqual(sync_ai.choose_victim([app(1, 9), app(2, 1), app(3, 5)]).pid, 1)
        self.assertEqual(sync_ai.choose_victim([app(1, 5), app(7, 5), app(3, 5)]).pid, 7)

    def test_waiting_in_a_line_is_not_a_deadlock(self):
        for _ in range(5):
            self.kernel.run(TRANSFER)
        self.until(self.all_ended)
        self.assertNotIn("killed", [p.state for p in self.kernel.processes.values()])


class AITests(Base):
    @classmethod
    def setUpClass(cls):
        cls.detector = sync_ai.Detector()

    def setUp(self):
        super().setUp()
        self.ai = sync_ai.monitor
        self.ai.detector = self.detector

    def test_a_fork_bomb_is_reported_and_stopped(self):
        apps = [self.kernel.run("cpu:1000", owner="bob") for _ in range(40)]
        self.ai.check()
        self.ai.check()
        session, reason, options = self.security.flags[0]
        self.assertEqual(len(self.security.flags), 1)          # reported once, not at every check
        self.assertIn("started 40 apps", reason)
        self.assertEqual((options["username"], options["lock_user"], options["revoke_session"]), ("bob", False, False))
        self.assertEqual([p.state for p in apps[:5]].count("killed"), 0)
        self.assertEqual([p.state for p in apps].count("killed"), 35)

    def test_other_users_apps_are_never_stopped(self):
        innocent = [self.kernel.run("cpu:1000", owner="ann") for _ in range(8)]
        bomb = [self.kernel.run("cpu:1000", owner="bob") for _ in range(40)]
        self.ai.check()
        self.assertNotIn("killed", [p.state for p in innocent])
        self.assertEqual([p.state for p in bomb].count("killed"), 35)

    def test_copies_of_a_fork_bomb_are_all_stopped(self):
        first = self.kernel.run("cpu:1000", owner="bob")
        copies = [self.kernel.run("cpu:1000", owner="bob", parent=first.processId) for _ in range(39)]
        self.ai.check()
        self.assertEqual({p.state for p in copies}, {"killed"})
        self.assertNotEqual(first.state, "killed")

    def test_only_stops_by_the_system_count(self):
        def end(pid, reason):
            self.ai.app_ended(SimpleNamespace(processId=pid, ownerId="bob", sessionId="s", state="Terminated",
                                              killed=reason is not None, killReason=reason))
        for pid in range(8):
            end(pid, None), end(pid + 100, "stopped by bob")
        self.ai.check()
        self.assertEqual(self.security.flags, [])
        for pid in range(200, 212):
            end(pid, "out of memory")
        self.ai.check()
        self.assertIn("had 12 apps stopped", self.security.flags[0][1])

    def test_stop_all_forgives_only_that_user_and_only_the_apps(self):
        self.security.happens("LOGIN_FAILED", "bob", 6)
        for name in ("ann", "bob"):
            [self.kernel.run("cpu:1000", owner=name) for _ in range(40)]
        self.ai.check()
        self.ai.stopped_all("bob")
        self.ai.check()
        report = {user["user"]: user for user in self.ai.report}
        self.assertEqual((report["bob"]["apps_started"], report["ann"]["apps_started"]), (0, 40))
        self.assertIn("6 failed sign-ins", report["bob"]["result"])
        self.assertTrue(report["bob"]["flagged"] and report["ann"]["flagged"])
        self.ai.stopped_all(None)                 # an admin stops the apps of everyone
        self.ai.check()
        self.assertFalse({user["user"]: user for user in self.ai.report}["ann"]["flagged"])

    def test_an_app_that_ends_during_a_check_is_not_counted_twice(self):
        app = SimpleNamespace(processId=1, ownerId="bob", sessionId="s", state="finished")
        self.kernel.getSchedulerStatus = lambda: {"appsPerUser": {"bob": 1}}
        self.ai.check()
        self.kernel.getSchedulerStatus = lambda: {}         # gone, but the listener comes a moment later
        self.ai.check()
        self.ai.app_ended(app)
        self.ai.check()
        self.assertEqual(self.ai.report[0]["apps_started"], 1)

    def test_processor_share_uses_the_ticks(self):
        self.ai.checked_at = time.monotonic() - 1           # one second on two CPUs is 100 ticks
        self.kernel.getSchedulerStatus = lambda: {"cpus": ["idle", "idle"], "cpuTicksPerUser": {"bob": 50.0},
                                                  "appsPerUser": {"bob": 1}}
        self.ai.check()
        self.assertEqual(self.ai.report[0]["processor_share"], "50%")

    def test_very_quick_apps_are_counted_too(self):
        for _ in range(50):
            self.kernel.run("cpu:0", owner="bob")
        self.until(self.all_ended)
        self.ai.check()
        self.assertIn("started 50 apps", self.security.flags[0][1])

    def test_password_guessing_is_reported(self):
        self.security.happens("LOGIN_FAILED", "ann", 6)
        self.ai.check()
        self.assertIn("6 failed sign-ins", self.security.flags[0][1])

    def test_probing_for_permissions_is_reported(self):
        self.security.happens("PERMISSION_DENIED", "ann", 8)
        self.ai.check()
        self.assertIn("refused permission 8 times", self.security.flags[0][1])

    def test_normal_use_is_not_suspicious(self):
        self.security.happens("LOGIN_FAILED", "ann", 2)
        self.security.happens("PERMISSION_DENIED", "ann", 3)
        for _ in range(4):
            self.kernel.run(TRANSFER)
            self.kernel.run(TRANSFER_BACK)
        for _ in range(5):
            self.ai.check()
            time.sleep(0.05)
        self.until(self.all_ended, 15)
        self.ai.check()
        self.assertEqual(self.security.flags, [])

    def test_when_switched_off_it_only_reports(self):
        sync_ai.sys_automatic_actions(self.console.session_id, "off")
        apps = [self.kernel.run("cpu:1000", owner="bob") for _ in range(40)]
        self.ai.check()
        self.assertEqual(self.security.flags, [])
        self.assertNotIn("killed", [p.state for p in apps])
        self.assertIn("Automatic actions are off", " ".join(self.kernel.log))

    def test_only_admins_can_switch_it(self):
        self.console.invoke("adduser", {"username": "ann", "password": "x"})
        session = self.security.sys_login("ann", "x")
        with self.assertRaises(PermissionError):
            sync_ai.sys_automatic_actions(session, "off")

    def test_an_attack_is_never_learned(self):
        [self.kernel.run("cpu:1000", owner="bob") for _ in range(40)]
        self.ai.automatic = False
        self.ai.check()
        self.assertEqual(len(self.ai.learned), 0)


class InterfaceTests(Base):
    def test_panels_need_the_signed_in_session(self):
        for panel in (sync_ai.locks_panel, sync_ai.ai_panel):
            self.assertTrue(panel(self.console.session_id))
            with self.assertRaises(PermissionError):
                panel("forged")

    def test_nothing_of_this_part_is_outside_the_sandbox(self):
        self.assertFalse({"create_deadlock", "race_condition", "locks", "ai_monitor"}
                         & set(self.console.commands))

    def test_hooks_of_the_new_window_are_used(self):
        console, seen, panels = Console(SecuritySpy()), {}, {}
        console.describe = lambda name, title, group, help, choices=None, confirm=None: seen.update({name: group})
        console.registerPanel = lambda title, function: panels.update({title: function})
        sync_ai.register(console)
        self.assertEqual(seen, {"automatic_actions": "Settings"})
        self.assertEqual(set(panels), {"Locks", "AI monitor"})
        console.invoke("login", {"username": "admin", "password": "demo"})
        actions = [row["_actions"] for row in panels["AI monitor"](console.session_id) if "_actions" in row]
        self.assertEqual(actions, [[["Turn off", "automatic_actions", {"setting": "off"}]]])

    def test_a_scheduler_that_refuses_our_steps_is_reported(self):
        sync_ai._started = False
        self.addCleanup(setattr, sync_ai, "_not_connected", "")
        self.kernel.registerStepHandler = lambda *_: (_ for _ in ()).throw(TypeError("Wrong step"))
        sync_ai.register(Console(SecuritySpy()))
        self.assertIn("Wrong step", sync_ai._not_connected)
        self.assertIsNone(sync_ai.sandbox_cpu())        # the sandbox then uses its own CPU

    def test_without_a_scheduler_the_sandbox_has_its_own_cpu(self):
        sync_ai.kernel = None
        self.assertIsNone(sync_ai.sandbox_cpu())


@unittest.skipIf(REAL_KERNEL is None, "cpu_scheduling_ipc.py is not here")
class RealSchedulerTests(unittest.TestCase):
    """The same promises on Layan's scheduler and Afifi's security part."""

    @classmethod
    def setUpClass(cls):
        import security
        cls.saved_ai, sync_ai._watch_users = sync_ai._watch_users, lambda: None
        sync_ai.kernel, sync_ai._started, sync_ai._not_connected = REAL_KERNEL, False, ""
        sync_ai._stopping = threading.Event()
        cls.reset()
        cls.console = Console(security)
        REAL_KERNEL.register(cls.console)
        sync_ai.register(cls.console)
        cls.console.invoke("login", {"username": "admin", "password": "Admin@123"})
        cls.detector = sync_ai.Detector()

    @staticmethod
    def reset():
        sync_ai.locks, sync_ai.sandbox_apps = sync_ai.LockManager(), sync_ai.SandboxApps()
        sync_ai.monitor = sync_ai.AIMonitor()

    @classmethod
    def tearDownClass(cls):
        sync_ai._watch_users = cls.saved_ai
        sync_ai._stop()

    def setUp(self):
        self.os = REAL_KERNEL.kernel
        sync_ai.monitor = sync_ai.AIMonitor()
        sync_ai.monitor.detector = self.detector
        self.first = max((e["id"] for e in self.os.events), default=0)

    def tearDown(self):
        self.console.invoke("killall", {})
        self.os.waitUntilAllFinished(5)

    def log(self):
        return " ".join(e["text"] for e in list(self.os.events) if e["id"] > self.first)

    until = Base.until

    def until_logged(self, text, seconds=10):
        end = time.monotonic() + seconds
        while text not in self.log():
            self.assertLess(time.monotonic(), end, self.log())
            time.sleep(0.02)

    def test_examples_on_the_real_scheduler(self):
        from process_sync.examples import EXAMPLES, load
        for example in EXAMPLES:
            for setup, kind in ((example.problem, "bad"), (example.fixed, "good")):
                if setup is None:
                    continue
                box = Sandbox(cpu=sync_ai.sandbox_cpu())
                self.addCleanup(box.close)
                load(box, setup)
                for _ in range(60):
                    if not box.step(patience=2):
                        break
                self.assertEqual(box.verdict()[1], kind, f"{example.name}: {box.verdict()[0]}")
                box.close()

    def sandbox(self, *programs, repeat=1, **settings):
        """Processes that a user makes, with the given settings, run until nobody can go on."""
        box = Sandbox(cpu=sync_ai.sandbox_cpu())
        self.addCleanup(box.close)
        for name, on in settings.items():
            box.set_option(name, on)
        for program in programs:
            box.create(program, repeat)
        self.finish(box)
        return box

    def finish(self, box):
        while box.step():
            pass

    def test_sandbox_processes_are_real_apps(self):
        box = Sandbox(cpu=sync_ai.sandbox_cpu())
        self.addCleanup(box.close)
        process = box.create(ADD)
        app = self.os.getProcess(process.app)
        self.assertEqual((app.processName, app.ownerId), ("Sandbox P1", "admin"))
        self.finish(box)
        self.assertEqual(process.state, "finished")
        self.until(lambda: app.state == "Terminated" and not app.killed, message="The app did not finish")
        self.assertGreaterEqual(app.cpuUsed, 3)             # a tick for each instruction
        self.until(lambda: not sync_ai.sandbox_apps.table, message="Something is left")

    def test_a_race_depends_on_the_lock_setting(self):
        box = self.sandbox(ADD, ADD)
        self.assertIn("RACE CONDITION", box.verdict()[0])
        self.assertEqual(box.files["a.txt"], "5")
        box = self.sandbox(ADD, ADD, ADD, repeat=5, protect=True, random_order=True)
        self.assertEqual((box.files["a.txt"], box.verdict()[1]), ("75", "good"))

    def test_a_deadlock_depends_on_the_settings(self):
        box = self.sandbox(A_THEN_B, B_THEN_A)
        self.assertIn("DEADLOCK: ", box.verdict()[0])
        box.set_option("recover", True)                     # also solves the one that exists already
        self.finish(box)
        self.assertIn("DEADLOCK SOLVED", box.verdict()[0])
        self.assertEqual([p.state for p in box.processes], ["finished", "killed"])
        self.until(lambda: self.os.liveCount == 0, message="Apps are left")
        box = self.sandbox(A_THEN_B, B_THEN_A, repeat=10, prevent=True, random_order=True)
        self.assertEqual((box.deadlocks, box.verdict()[1]), (0, "good"))

    def test_the_same_processes_again_with_another_setting(self):
        box = self.sandbox(ADD, ADD)
        self.assertEqual(box.verdict()[1], "bad")
        box.set_option("protect", True)
        box.again()
        self.finish(box)
        self.assertEqual((box.files["a.txt"], box.verdict()[1]), ("10", "good"))

    def test_an_app_that_is_ended_elsewhere_gives_back_its_locks(self):
        box = Sandbox(cpu=sync_ai.sandbox_cpu())
        self.addCleanup(box.close)
        one, two = box.create("lock a.txt; work; work"), box.create("lock a.txt; unlock a.txt")
        box.step(one.pid), box.step(two.pid)
        self.os.killProcess(one.app, "test")
        self.until(lambda: one.state == "killed", message="The sandbox did not notice")
        self.finish(box)
        self.assertEqual(two.state, "finished")

    def test_trying_things_in_the_sandbox_is_not_suspicious(self):
        for _ in range(6):
            self.sandbox(*[ADD] * 12)
            sync_ai.monitor.check()
        self.assertNotIn(True, [user["flagged"] for user in sync_ai.monitor.report])

    def test_every_mix_of_settings_does_what_it_promises(self):
        for number in range(16):
            protect, prevent, recover, shuffle = (bool(number & bit) for bit in (1, 2, 4, 8))
            with self.subTest(protect=protect, prevent=prevent, recover=recover, random_order=shuffle):
                box = self.sandbox(ADD, ADD, A_THEN_B, B_THEN_A, "read a.txt; read b.txt; write a.txt",
                                   "read b.txt; read a.txt; write b.txt", repeat=3, protect=protect,
                                   prevent=prevent, recover=recover, random_order=shuffle)
                if protect:
                    self.assertEqual(box.lost, 0)
                if prevent:
                    self.assertEqual(box.deadlocks, 0)
                if prevent or recover:
                    self.assertFalse(box.alive())
                else:
                    self.assertTrue(not box.alive() or box.cycle())
                box.close()

    def test_many_transfers_take_turns(self):
        REAL_KERNEL.registerApp("Test transfer", "For this test", TRANSFER)
        for _ in range(12):
            REAL_KERNEL.startApp(self.console.session_id, "Test transfer")
        self.assertTrue(self.os.waitUntilAllFinished(20))
        self.assertNotIn("Deadlock", self.log())
        self.assertNotIn("failed", self.log())

    def test_the_fork_bomb_is_ended_for_good(self):
        self.console.invoke("breakit", {"attack": "Fork bomb"})
        end = time.monotonic() + 10
        while self.os.liveCount < 20:
            self.assertLess(time.monotonic(), end, "The bomb did not grow")
            time.sleep(0.02)
        sync_ai.monitor.check()
        self.assertTrue(self.os.waitUntilAllFinished(2), f"{self.os.liveCount} copies are still alive")
        self.assertIn("looks suspicious", self.log())

    def test_stopping_your_own_apps_is_not_suspicious(self):
        for _ in range(12):
            REAL_KERNEL.startApp(self.console.session_id, "Runaway app")
        sync_ai.monitor.check()
        self.console.invoke("killall", {})
        self.os.waitUntilAllFinished(5)
        sync_ai.monitor.check()
        self.assertFalse(sync_ai.monitor.report[0]["flagged"], sync_ai.monitor.report)

    def test_after_stop_all_the_next_apps_are_left_alone(self):
        self.console.invoke("breakit", {"attack": "Launch 100 apps"})
        sync_ai.monitor.check()
        self.assertTrue(sync_ai.monitor.report[0]["flagged"], sync_ai.monitor.report)
        self.console.invoke("killall", {})
        self.assertTrue(self.os.waitUntilAllFinished(5))
        for _ in range(10):                   # as many as "Fight over one file"
            REAL_KERNEL.startApp(self.console.session_id, "Runaway app")
        sync_ai.monitor.check()
        self.assertEqual(self.os.liveCount, 10)
        self.assertFalse(sync_ai.monitor.report[0]["flagged"], sync_ai.monitor.report)
        self.console.invoke("killall", {})
        self.assertTrue(self.os.waitUntilAllFinished(5))
        self.console.invoke("breakit", {"attack": "Launch 100 apps"})     # a new attack is still noticed
        sync_ai.monitor.check()
        self.assertTrue(sync_ai.monitor.report[0]["flagged"], sync_ai.monitor.report)
        self.assertLessEqual(self.os.liveCount, sync_ai.KEEP_APPS)


if __name__ == "__main__":
    unittest.main()
