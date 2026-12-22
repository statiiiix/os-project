"""The desktop window, driven like a user would. Skipped when there is no display."""
import _tkinter
import threading
import time
import tkinter as tk
import unittest
from tkinter import ttk
from unittest import mock

import sync
from gui import gui
from gui.core import Console
from gui.demo import DemoSecurity


class Window:
    """Finds and uses the widgets of an open window."""

    def __init__(self, root):
        self.root = root

    def all(self, kind, parent=None):
        found = []
        for child in (parent or self.root).winfo_children():
            found += ([child] if isinstance(child, kind) and child.winfo_viewable() else []) + self.all(kind, child)
        return found

    def wait(self, ready=lambda: False, seconds=0.1):
        # One event at a time, because update() does not return while an animation is running.
        end = time.time() + seconds
        while time.time() < end:
            if not self.root.tk.dooneevent(_tkinter.DONT_WAIT):
                if ready():
                    return True
                time.sleep(0.005)
        return ready()

    def button(self, text):
        return next(b for b in self.all(ttk.Button) if str(b["text"]) == text)

    def texts(self):
        return [str(label["text"]) for label in self.all(tk.Label)]

    def shows(self, text, seconds=3):
        return self.wait(lambda: any(text in shown for shown in self.texts()), seconds)

    @property
    def nav(self):
        return next(t for t in self.all(ttk.Treeview) if str(t["style"]) == "Services.Treeview")

    def fill(self, *values):
        for entry, value in zip(self.all(ttk.Entry), values):
            entry.delete(0, "end")
            entry.insert(0, value)

    def focus(self):
        """The widget with the keyboard. Takes the keyboard back if another program has it."""
        if self.root.focus_get() is None:
            self.root.focus_lastfor().focus_force()
            self.wait(lambda: self.root.focus_get() is not None, 1)
        return self.root.focus_lastfor()

    def key(self, name):
        self.focus().event_generate(f"<{name}>")
        self.wait()

    def pick(self, name):
        """Click a row of the menu."""
        self.nav.see(name)
        self.root.update()
        x, y, width, height = self.nav.bbox(name)
        for event in ("<Button-1>", "<ButtonRelease-1>"):
            self.nav.event_generate(event, x=x + width - 10, y=y + height // 2)
        self.wait()


class GuiTests(unittest.TestCase):
    def setUp(self):
        self.deleted, self.release, self.threads = [], threading.Event(), []
        self.addCleanup(self.release.set)

    def drive(self, steps, size="1280x720"):
        """Open the window, sign in, open System services and run ``steps(window)``."""
        console = Console(DemoSecurity())

        def delete(session_id, path):
            self.deleted.append(path)
            return f"Deleted {path}"

        def slow(session_id):
            self.threads.append(threading.current_thread())
            self.release.wait(10)
            return "Slow result"

        console.register("ls", lambda session_id, path="/": "[file]  a.txt")
        console.register("rm", delete)
        console.register("aieval", slow)
        sync.register(console)
        attributes = tk.Tk.wm_attributes

        def windowed(root, *args):
            return None if args and args[0] == "-fullscreen" else attributes(root, *args)

        failures = []

        def loop(root, n=0):
            window = Window(root)
            root.report_callback_exception = lambda kind, error, trace: failures.append(error)
            try:
                root.geometry(size)
                window.wait()
                root.focus_force()
                window.fill("admin", "demo")
                window.button("Sign in").invoke()
                self.assertTrue(window.wait(lambda: console.session_id and window.all(ttk.Button)
                                            and "Desktop" in window.texts(), 3))
                window.button("System services").invoke()
                window.wait()
                steps(window)
            finally:
                self.release.set()
                root.destroy()

        try:
            tk.Tk().destroy()
        except tk.TclError:
            self.skipTest("no display")
        with mock.patch.object(tk.Tk, "attributes", windowed), mock.patch.object(tk.Misc, "mainloop", loop):
            gui.open_window(console, "Test")
        self.assertEqual(failures, [])

    def test_delete_asks_first(self):
        def steps(window):
            window.pick("rm")
            window.fill("/a.txt")
            with mock.patch.object(gui.messagebox, "askokcancel", return_value=False) as ask:
                window.button("Delete").invoke()
                window.wait()
                self.assertIn("/a.txt", ask.call_args.args[1])
                self.assertEqual(ask.call_args.kwargs["default"], "cancel")
                self.assertEqual(self.deleted, [])
                self.assertEqual(window.all(ttk.Entry)[0].get(), "/a.txt")
                ask.return_value = True
                window.button("Delete").invoke()
                self.assertTrue(window.shows("Deleted /a.txt"))
            self.assertEqual(self.deleted, ["/a.txt"])

        self.drive(steps)

    def test_missing_value_is_reported_without_asking(self):
        def steps(window):
            window.pick("rm")
            with mock.patch.object(gui.messagebox, "askokcancel") as ask:
                window.button("Delete").invoke()
                self.assertTrue(window.shows("Please fill in: Path"))
                ask.assert_not_called()
            self.assertFalse(window.button("Delete").instate(["disabled"]))

        self.drive(steps)

    def test_window_responds_while_a_service_works(self):
        def steps(window):
            window.pick("aieval")
            window.button("Test AI detector").invoke()
            window.button("Test AI detector").invoke()
            self.assertTrue(window.shows("Working…"))
            self.assertTrue(window.all(ttk.Progressbar))
            self.assertTrue(window.button("Test AI detector").instate(["disabled"]))
            self.release.set()
            self.assertTrue(window.shows("Slow result"))
            self.assertFalse(any("Working…" in text for text in window.texts()))
            self.assertFalse(window.button("Test AI detector").instate(["disabled"]))
            self.assertEqual(len(self.threads), 1)
            self.assertIsNot(self.threads[0], threading.main_thread())

        self.drive(steps)

    def test_late_result_does_not_appear_on_another_page(self):
        def steps(window):
            window.pick("aieval")
            window.button("Test AI detector").invoke()
            window.pick("ls")
            self.release.set()
            window.wait(seconds=0.5)
            self.assertFalse(any("Slow result" in text for text in window.texts()))
            window.button("Terminal").invoke()
            window.wait()
            self.assertIn("Slow result", window.all(tk.Text)[0].get("1.0", "end"))

        self.drive(steps)

    def test_arrow_keys_walk_the_whole_menu(self):
        def steps(window):
            nav = window.nav
            rows = [row for group in nav.get_children() for row in (group, *nav.get_children(group))]
            window.pick("whoami")
            nav.focus_set()
            for row in rows[rows.index("whoami") + 1:]:
                window.key("Down")
                self.assertEqual((nav.focus(), window.focus()), (row, nav))
            self.assertTrue(all(nav.item(group, "open") for group in nav.get_children()))
            self.assertEqual(nav.selection(), ("semaphore",))
            window.pick("spawn")
            nav.focus_set()
            window.key("Return")                        # opens the app and moves into it
            self.assertTrue(window.button("Create process"))
            self.assertIsNot(window.focus(), nav)

        self.drive(steps)

    def test_enter_moves_into_the_form(self):
        def steps(window):
            window.pick("whoami")
            window.nav.focus_set()
            while window.nav.focus() != "ls":
                window.key("Down")
            self.assertIs(window.focus(), window.nav)
            window.key("Return")
            self.assertIs(window.focus(), window.all(ttk.Entry)[0])

        self.drive(steps)

    def test_click_opens_and_closes_a_group(self):
        def steps(window):
            group = window.nav.get_children()[1]
            for expected in (False, True):
                window.pick(group)
                self.assertEqual(bool(window.nav.item(group, "open")), expected)

        self.drive(steps)

    def test_help_works_with_the_keyboard(self):
        def steps(window):
            window.pick("rm")
            window.key("Shift-Tab")
            self.assertEqual(str(window.focus()["text"]), "ⓘ")
            self.assertTrue(window.wait(lambda: window.focus() and any(
                "Where the file or folder is" in text for text in window.texts()), 3))
            window.key("Tab")
            self.assertFalse(any("Where the file or folder is" in text for text in window.texts()))

        self.drive(steps)

    def test_process_sandbox(self):
        def steps(window):
            window.button("Process Sync").invoke()
            window.wait()
            panel = next(w for w in window.all(tk.Frame) if type(w).__name__ == "SyncPanel")
            for _ in range(2):
                window.button("Create process").invoke()        # adds 5 to a.txt
            window.wait(seconds=0.2)
            self.assertEqual(panel.sandbox.files["a.txt"], "0")     # nothing runs by itself
            panel.speed.set(2.3)
            window.button("Run").invoke()
            self.assertTrue(window.shows("WORK WAS LOST"))
            self.assertEqual(panel.sandbox.files["a.txt"], "5")
            window.button("Start over").invoke()

            panel._edit("fly a.txt", 1)
            window.button("Create process").invoke()
            self.assertTrue(window.shows("not an instruction"))
            for program in ("lock a.txt\nlock b.txt", "lock b.txt\nlock a.txt"):
                panel._edit(program, 1)
                window.button("Create process").invoke()
            window.button("Run").invoke()
            self.assertTrue(window.shows("DEADLOCK"))
            panel.table.selection_set("1")
            window.wait()
            self.assertTrue(window.button("Step this one").instate(["disabled"]))
            window.button("Kill").invoke()
            self.assertFalse(panel.sandbox.cycle())
            panel.name.variable.set("new.txt")
            window.button("Save file").invoke()                 # also while it runs
            self.assertIn("new.txt", panel.sandbox.files)
            sandbox = panel.sandbox
            panel.destroy()
            self.assertTrue(sandbox.closed)                     # closing the app ends its processes

        self.drive(steps)


if __name__ == "__main__":
    unittest.main()
