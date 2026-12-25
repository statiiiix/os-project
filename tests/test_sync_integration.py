"""The process sandbox, and its commands in the team console."""
import os
import random
import threading
import time
import unittest

import sync
from gui.core import Console
from gui.demo import DemoSecurity
from process_sync.examples import EXAMPLES, load
from process_sync.sandbox import BLOCKED, INSTRUCTIONS, Sandbox

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ADD = "read a.txt; add 5; write a.txt"
SAFE = "lock a.txt; read a.txt; add 5; write a.txt; unlock a.txt"


class SandboxTests(unittest.TestCase):
    def setUp(self):
        self.box = Sandbox()
        self.addCleanup(self.box.close)

    def run_all(self, *programs, repeat=1, semaphores=None):
        for program in programs:
            self.box.create(program, repeat, semaphores)
        for _ in range(5000):
            if not self.box.step():
                return
        self.fail("It did not end.")

    def said(self, text):
        return any(text in event.text for event in self.box.events)

    def test_work_is_lost_without_a_lock(self):
        self.run_all(ADD, ADD)
        self.assertEqual(self.box.files["a.txt"], "5")
        self.assertEqual(self.box.expected["a.txt"], 10)
        self.assertIn("WORK WAS LOST", self.box.verdict()[0])

    def test_a_lock_keeps_all_work_in_any_order(self):
        self.box.random_order = True
        self.run_all(SAFE, SAFE, SAFE, repeat=30)
        self.assertEqual(self.box.files["a.txt"], "450")
        self.assertEqual(self.box.verdict()[1], "good")

    def test_a_lock_does_not_help_if_one_process_ignores_it(self):
        self.run_all(SAFE, ADD)
        self.assertTrue(self.said("without asking"))

    def test_the_user_chooses_the_order(self):
        first, second = self.box.create(ADD), self.box.create(ADD)
        for pid in (1, 1, 1, 2, 2, 2):
            self.box.step(pid)
        self.assertEqual(self.box.files["a.txt"], "10")
        self.assertEqual((first.state, second.state), ("finished", "finished"))

    def test_nothing_happens_without_the_cpu(self):
        process = self.box.create(ADD)
        time.sleep(0.05)
        self.assertIsNone(process.memory)

    def test_deadlock_stays_until_somebody_is_killed(self):
        one, two = self.box.create("lock a.txt; lock b.txt"), self.box.create("lock b.txt; lock a.txt")
        while self.box.step():
            pass
        self.assertIn("DEADLOCK", self.box.verdict()[0])
        with self.assertRaises(ValueError):
            self.box.step(one.pid)
        self.box.kill(two.pid)
        self.assertEqual(self.box.cycle(), [])
        self.assertTrue(self.box.step())

    def test_the_os_can_break_a_deadlock(self):
        self.box.recover = True
        self.run_all("lock a.txt; lock b.txt; unlock b.txt; unlock a.txt",
                     "lock b.txt; lock a.txt; unlock a.txt; unlock b.txt")
        self.assertEqual(sorted(p.state for p in self.box.processes), ["finished", "killed"])

    def test_a_stopped_process_keeps_its_lock(self):
        one, two = self.box.create(SAFE), self.box.create(SAFE)
        self.box.step(one.pid)
        self.box.stop(one.pid)
        while self.box.step():
            pass
        self.assertEqual(two.state, BLOCKED)
        self.box.stop(one.pid, False)
        while self.box.step():
            pass
        self.assertEqual(self.box.files["a.txt"], "10")

    def test_killing_in_the_middle_frees_the_lock(self):
        one, two = self.box.create(SAFE), self.box.create(SAFE)
        self.box.step(one.pid)
        self.box.step(two.pid)
        self.box.kill(one.pid)
        while self.box.step():
            pass
        self.assertEqual((self.box.files["a.txt"], two.state), ("5", "finished"))

    def test_semaphores_keep_a_buffer_in_order(self):
        self.run_all("wait free; set 7; put q; signal items", "wait items; take q; signal free",
                     repeat=20, semaphores={"free": 2, "items": 0})
        self.assertEqual(self.box.files["q"], "")
        self.assertEqual(self.box.semaphores, {"free": 2, "items": 0})
        self.assertEqual(self.box.verdict()[1], "good")

    def test_the_user_can_wake_a_waiting_process(self):
        self.run_all("wait s; work", semaphores={"s": 0})
        self.assertIn("STUCK", self.box.verdict()[0])
        self.box.set_semaphore("s", 1)
        while self.box.step():
            pass
        self.assertEqual(self.box.processes[0].state, "finished")

    def test_changes_by_others_are_noticed(self):
        self.box.create("read a.txt; check a.txt")
        self.box.step()
        self.box.disk.write("a.txt", "9")           # like the terminal does
        self.box.step()
        self.assertTrue(self.said("somebody in the terminal changed it"))

    def test_mistakes_crash_only_that_process(self):
        self.run_all("add 5", "read missing.txt", "unlock a.txt", ADD)
        self.assertEqual([p.state for p in self.box.processes], ["crashed"] * 3 + ["finished"])

    def test_bad_programs_are_explained(self):
        for program, reason in (("", "at least one"), ("fly a.txt", "not an instruction"), ("read", "needs a file"),
                                ("read ../x", "without spaces or slashes")):
            with self.assertRaisesRegex(ValueError, reason):
                self.box.create(program)

    def test_random_programs_never_break_the_sandbox(self):
        values = {"file": ["a.txt", "b.txt"], "value": ["1", "x", "b.txt"], "semaphore": ["s", "t"], "": [""]}
        end, before = time.time() + 3, threading.active_count()
        while time.time() < end:
            box = Sandbox()
            box.random_order, box.recover = True, random.random() < 0.5
            for _ in range(200):
                try:
                    chance = random.random()
                    if chance < 0.12:
                        words = random.choices(list(INSTRUCTIONS), k=random.randint(1, 7))
                        box.create("\n".join(f"{w} {random.choice(values[INSTRUCTIONS[w][0]])}" for w in words),
                                   random.randint(0, 3))
                    elif chance < 0.2:
                        pid = random.choice(box.processes).pid
                        random.choice([box.kill, box.stop, lambda p: box.stop(p, False)])(pid)
                    elif chance < 0.23:
                        box.set_file("a.txt", random.choice(["0", "", "hello"]))
                    else:
                        box.step()
                except (ValueError, IndexError):
                    pass
                self.assertIsNone(box._cpu)
                self.assertFalse([p for p in box.holder.values() if p.ended])
                for process in box.alive():
                    self.assertNotEqual(process in box._queue, process.state == BLOCKED)
            box.close()
        time.sleep(0.2)
        self.assertLessEqual(threading.active_count(), before)      # every thread has ended


# What the sandbox must report when nobody helps: (problem, fix).
SHOWS = {
    "Race condition": ("balance.txt says 150 but should say 200", "good"),
    "One process ignores the lock": ("WORK WAS LOST", "good"),
    "Deadlock": ("DEADLOCK: P1 → P2 → P1", None),
    "Forgotten unlock": ("DEADLOCK: P1 → P1", "good"),
    "Starvation": ("STARVATION: P3", "good"),
    "Producer and consumer": ("mistake", "good"),
    "Readers and writers": ("mistake", "good"),
}


class ExampleTests(unittest.TestCase):
    def setUp(self):
        self.box = Sandbox()
        self.addCleanup(self.box.close)

    def verdict_of(self, setup):
        load(self.box, setup)
        self.assertEqual({p.state for p in self.box.processes}, {"ready"})      # it waits for Run
        for _ in range(100):
            if not self.box.step():
                break
        return self.box.verdict()

    def test_every_example_shows_what_it_says(self):
        self.assertEqual([example.name for example in EXAMPLES], list(SHOWS))
        for example in EXAMPLES:
            problem, fixed = SHOWS[example.name]
            text, kind = self.verdict_of(example.problem)
            self.assertIn(problem, text)
            self.assertEqual(kind, "bad", example.name)
            self.assertEqual(example.fixed is None, fixed is None)
            if example.fixed:
                self.assertEqual(self.verdict_of(example.fixed)[1], fixed, example.name)

    def test_an_example_leaves_the_files_of_the_user_alone(self):
        self.box.set_file("a.txt", "mine")
        made = load(self.box, EXAMPLES[0].problem)
        self.assertEqual(made, {"balance.txt"})
        load(self.box, EXAMPLES[2].problem, made)
        self.assertNotIn("balance.txt", self.box.files)
        self.assertEqual(self.box.files["a.txt"], "mine")

    def test_a_fair_lock_is_not_starvation(self):
        for _ in range(8):
            self.box.create(SAFE, 0)
        for _ in range(400):
            self.box.step()
            self.assertIsNone(self.box.starving())

    def test_the_page_loads_an_example_and_waits(self):
        from PySide6.QtWidgets import QApplication
        from sync_panel import SyncPanel
        self.app = QApplication.instance() or QApplication([])
        page = SyncPanel(None, self.box)
        self.addCleanup(page.deleteLater)
        self.addCleanup(page.timer.stop)
        page.sandbox.set_option("recover", True)
        names = [page.example.itemText(i) for i in range(page.example.count())]
        page.example.setCurrentIndex(names.index("Race condition"))
        page._do(page.show_example)
        self.assertFalse(page.running)
        self.assertEqual(len(self.box.processes), 2)
        self.assertIn("Both read 100", page.lesson.text())
        self.assertTrue(page.fix_button.isVisibleTo(page))
        page.fix_button.click()
        self.assertIn("critical section", page.lesson.text())
        self.assertIn("lock balance.txt", self.box.processes[0].text)
        page.example.setCurrentIndex(names.index("Deadlock"))
        page._do(page.show_example)
        self.assertNotIn("balance.txt", page.history.toPlainText())         # nothing of the last example is left
        self.assertFalse(page.fix_button.isVisibleTo(page) or page.problem_button.isVisibleTo(page))
        self.assertFalse(self.box.recover or page.switches["recover"].isChecked())
        page.start_over()
        self.assertEqual((page.example.currentIndex(), page.lesson.isVisibleTo(page)), (0, False))


class ConsoleTests(unittest.TestCase):
    def setUp(self):
        self.console = Console(DemoSecurity())
        sync.register(self.console)

    def run_line(self, line):
        if self.console.session_id is None:
            self.console.invoke("login", {"username": "admin", "password": "demo"})
        return self.console.line(line, lambda label: "")

    def test_requires_login(self):
        with self.assertRaises(ValueError):
            self.console.line("ps", lambda label: "")
        with self.assertRaises(Exception):
            sync.sys_run(session_id="forged")

    def test_the_same_sandbox_from_the_terminal(self):
        self.run_line(f'spawn "{ADD}"')
        self.run_line(f'spawn "{ADD}"')
        self.assertIn("ready", self.run_line("ps").lower())
        self.assertIn("WORK WAS LOST", self.run_line("run"))
        self.run_line('spawn "wait door" 0')
        self.run_line("semaphore door 0")
        self.assertIn("STUCK", self.run_line("run"))
        self.assertIn("ended", self.run_line("kill 3"))

    def test_another_session_starts_empty(self):
        self.run_line(f'spawn "{ADD}"')
        self.run_line("logout")
        self.assertEqual(self.run_line("ps"), "Nothing to show.")

    def test_app_is_on_the_desktop(self):
        self.assertIn("Process Sync", self.console.apps)


if __name__ == "__main__":
    unittest.main()
