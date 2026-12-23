"""The window, driven like a user would. It is not shown, so it also runs on a computer without a display."""
import os
import threading
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import (
        QApplication, QCheckBox, QComboBox, QDialog, QLabel, QLineEdit, QProgressBar, QPushButton, QToolTip,
    )
except ImportError as error:
    raise unittest.SkipTest(f"PySide6 is not installed: {error}")

import sync
from gui import gui, theme, widgets
from gui.core import Console
from gui.demo import DemoSecurity


def wait(ready=lambda: False, seconds=0.1):
    end = time.time() + seconds
    while time.time() < end and not ready():
        QTest.qWait(10)
    return ready()


class GuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        theme.apply(cls.app)

    def setUp(self):
        self.deleted, self.release, self.threads = [], threading.Event(), []
        self.console = console = Console(DemoSecurity())

        def delete(session_id, path):
            self.deleted.append(path)
            return f"Deleted {path}"

        def slow(session_id):
            self.threads.append(threading.current_thread())
            self.release.wait(10)
            return "Slow result"

        console.register("ls", lambda session_id, path="/": "[file]  a.txt")
        console.register("rm", delete)
        console.register("write", lambda session_id, path, text: f"Wrote {text}")
        console.register("aieval", slow)
        console.register("iofault", lambda session_id, device, faulty: str(faulty), admin_only=True)
        console.register("launch", lambda session_id, appName: f"Started {appName}")
        console.describe("launch", "Start an app", "Apps", "Starts one app.", {"appName": lambda: ["Editor", "Game"]},
                         "Start it?")
        sync.register(console)
        self.events = [{"id": 1, "time": "10:00:00", "text": "Editor started", "level": "info"}]
        self.panel_threads = set()

        def files(session_id):
            self.panel_threads.add(threading.current_thread())
            return [{"name": "a.txt", "_actions": [["Read", "ls", {"path": "/a.txt"}], ["Write", "write", {"path": "/a.txt"}],
                                                   ["Delete", "rm", {"path": "/a.txt"}]]}]

        console.registerPanel("CPUs", lambda session_id: {"CPU busy": "50%"})
        console.registerPanel("My files", files)
        console.registerFeed(lambda session_id, after=0: [e for e in self.events if e["id"] > after])
        self.window = gui.Window(console, "Test")
        self.window.resize(1240, 800)
        self.window.show()
        self.window.activateWindow()
        self.addCleanup(self.close)
        self.window.username.setText("admin")
        self.window.password.setText("demo")
        self.press("Sign in")
        self.assertTrue(wait(lambda: self.window.view == "home", 3))

    def close(self):
        self.release.set()
        self.window.close()
        self.window.deleteLater()
        wait(seconds=0.02)

    # What the user sees and does
    def all(self, kind):
        return [w for w in self.window.findChildren(kind) if w.isVisible()]

    def button(self, text):
        return next(b for b in self.all(QPushButton) if b.text() == text)

    def press(self, text):
        QTest.mouseClick(self.button(text), Qt.MouseButton.LeftButton)

    def texts(self):
        return [label.text() for label in self.all(QLabel)]

    def shows(self, text, seconds=3):
        return wait(lambda: any(text in shown for shown in self.texts()), seconds)

    def key(self, key, modifier=Qt.KeyboardModifier.NoModifier):
        QTest.keyClick(self.app.focusWidget(), key, modifier)

    def pick(self, key):
        """Click a row of the menu."""
        menu = self.window.menu
        item = menu.find(key)
        if item.parent():
            item.parent().setExpanded(True)
        menu.scrollToItem(item)
        QTest.mouseClick(menu.viewport(), Qt.MouseButton.LeftButton, pos=menu.visualItemRect(item).center())

    def field(self, name):
        return self.window.entries[name][0]

    def cells(self):
        grid = self.window.dashboard.grid
        return [grid.item(r, c).text() for r in range(grid.rowCount()) for c in range(grid.columnCount()) if grid.item(r, c)]

    def test_dashboard_shows_panels_and_events(self):
        self.pick("dashboard")
        self.assertTrue(wait(lambda: self.window.dashboard.grid is not None, 3))
        self.assertEqual(self.cells(), ["CPU busy", "50%"])
        self.events.append({"id": 2, "time": "10:00:01", "text": "Editor ended", "level": "warning"})
        log = self.window.dashboard.log
        self.assertTrue(wait(lambda: "Editor ended" in log.toPlainText(), 3))       # by itself
        self.assertEqual(log.toPlainText().count("Editor started"), 1)
        self.press("My files")
        self.assertTrue(wait(lambda: "a.txt" in self.cells(), 3))
        self.assertNotIn(threading.main_thread(), self.panel_threads)

    def test_dashboard_buttons(self):
        self.pick("dashboard")
        self.press("My files")
        self.assertTrue(wait(lambda: any(b.text() == "Delete" for b in self.all(QPushButton)), 3))
        with mock.patch.object(gui, "confirm", return_value=False) as ask:
            self.press("Delete")
            self.assertIn("/a.txt", ask.call_args.args[1])
            wait()
            self.assertEqual(self.deleted, [])
            ask.return_value = True
            self.press("Delete")
            self.assertTrue(self.shows("Deleted /a.txt"))
        self.assertEqual(self.window.view, "dashboard")
        self.press("Write")                                     # the text is missing, so the form asks for it
        self.assertEqual((self.window.view, self.field("path").text()), ("write", "/a.txt"))
        self.assertTrue(self.field("text").hasFocus())
        self.press("Back to Dashboard")
        self.press("Read")
        self.assertTrue(wait(lambda: self.window.pending == 0, 3))
        self.assertEqual(self.window.view, "ls")

    def test_dashboard_pauses_when_nobody_is_there(self):
        self.pick("dashboard")
        board = self.window.dashboard
        self.assertTrue(wait(lambda: board.grid is not None and not board.loading, 3))
        board.tick()
        wait(lambda: not board.loading, 3)
        board.used -= 1000
        with mock.patch.object(board, "refresh") as refresh:
            board.tick()
            refresh.assert_not_called()
        self.pick("home")
        self.assertFalse(board.timer.isActive())

    def test_delete_asks_first(self):
        self.pick("rm")
        self.field("path").setText("/a.txt")
        with mock.patch.object(gui, "confirm", return_value=False) as ask:
            self.press("Delete")
            self.assertIn("/a.txt", ask.call_args.args[1])
            wait()
            self.assertEqual(self.deleted, [])
            self.assertEqual(self.field("path").text(), "/a.txt")
            ask.return_value = True
            self.press("Delete")
            self.assertTrue(self.shows("Deleted /a.txt"))
        self.assertEqual(self.deleted, ["/a.txt"])

    def test_enter_in_a_question_cancels(self):
        def answer(dialog):
            dialog.show()
            self.assertTrue(dialog.cancel_button.isDefault())
            self.assertIs(dialog.focusWidget(), dialog.cancel_button)
            QTest.keyClick(dialog.cancel_button, Qt.Key.Key_Return)
            return dialog.result()

        with mock.patch.object(QDialog, "exec", answer):
            self.assertFalse(widgets.confirm(self.window, "Delete it?", "It is gone after that.", "Delete"))

    def test_missing_value_is_reported_without_asking(self):
        self.pick("rm")
        with mock.patch.object(gui, "confirm") as ask:
            self.press("Delete")
            self.assertTrue(self.shows("Please fill in: Path"))
            ask.assert_not_called()
        self.assertTrue(self.button("Delete").isEnabled())

    def test_wrong_password_is_explained_on_the_sign_in_page(self):
        self.press("Sign out")
        self.assertTrue(wait(lambda: self.window.view == "login", 3))
        self.window.password.setText("wrong")
        self.press("Sign in")
        self.assertTrue(self.shows("Incorrect username or password."))
        self.assertEqual(self.window.password.text(), "")
        self.assertTrue(self.button("Sign in").isEnabled())

    def test_window_responds_while_a_service_works(self):
        self.pick("aieval")
        self.press("Test AI detector")
        self.press("Test AI detector")
        self.assertTrue(self.shows("Working…"))
        self.assertTrue(self.all(QProgressBar))
        self.assertFalse(self.button("Test AI detector").isEnabled())
        self.release.set()
        self.assertTrue(self.shows("Slow result"))
        self.assertFalse(any("Working…" in text for text in self.texts()))
        self.assertTrue(self.button("Test AI detector").isEnabled())
        self.assertEqual(len(self.threads), 1)
        self.assertIsNot(self.threads[0], threading.main_thread())

    def test_late_result_does_not_appear_on_another_page(self):
        self.pick("aieval")
        self.press("Test AI detector")
        self.pick("ls")
        self.release.set()
        wait(seconds=0.5)
        self.assertFalse(any("Slow result" in text for text in self.texts()))
        self.pick("terminal")
        self.assertIn("Slow result", self.window.output.toPlainText())

    def test_arrow_keys_walk_the_whole_menu(self):
        menu = self.window.menu
        menu.expandAll()
        self.pick("home")
        self.assertIs(self.app.focusWidget(), menu)
        for item in list(menu.items())[1:]:
            self.key(Qt.Key.Key_Down)
            self.assertIs(menu.currentItem(), item)
            self.assertIs(self.app.focusWidget(), menu)
            if not item.data(0, gui.KEY).startswith("group:"):
                self.assertEqual(self.window.view, item.data(0, gui.KEY))

    def test_enter_moves_into_the_page(self):
        menu = self.window.menu
        for page, inside in (("ls", lambda: self.field("path")), ("terminal", lambda: self.window.line)):
            menu.setFocus()
            menu.setCurrentItem(menu.find(page))
            self.assertIs(self.app.focusWidget(), menu)
            self.key(Qt.Key.Key_Return)
            self.assertIs(self.app.focusWidget(), inside())
        menu.setFocus()
        menu.setCurrentItem(menu.find("Process Sync"))
        self.key(Qt.Key.Key_Return)
        self.assertTrue(self.window.screens["Process Sync"].isAncestorOf(self.app.focusWidget()))

    def test_click_opens_and_closes_a_group(self):
        item = self.window.menu.find("group:Files")
        for expected in (True, False):
            self.pick("group:Files")
            self.assertEqual(item.isExpanded(), expected)

    def test_search_finds_a_service(self):
        search, menu = self.window.search, self.window.menu
        QTest.keyClicks(search, "fold")
        self.assertEqual([i.text(0) for i in menu.items() if not i.isHidden() and i.parent()], ["List folder"])
        QTest.keyClick(search, Qt.Key.Key_Return)
        self.assertEqual(self.window.view, "ls")
        self.assertFalse(any(item.isHidden() for item in menu.items()))
        QTest.keyClicks(search, "semaphore")            # it is done in the Process Sync app
        QTest.keyClick(search, Qt.Key.Key_Return)
        self.assertEqual(self.window.view, "Process Sync")
        QTest.keyClicks(search, "xyz")
        self.assertTrue(self.shows("No service matches."))

    def test_help_works_with_the_keyboard(self):
        self.pick("rm")
        self.key(Qt.Key.Key_Backtab)
        self.assertIsInstance(self.app.focusWidget(), widgets.HelpIcon)
        self.assertTrue(wait(lambda: "Where the file or folder is" in QToolTip.text(), 3))
        self.key(Qt.Key.Key_Tab)
        self.assertIs(self.app.focusWidget(), self.field("path"))
        self.assertTrue(wait(lambda: not QToolTip.isVisible(), 3))

    def test_the_next_form_gets_the_keyboard(self):
        for name in ("rm", "write", "ls"):
            self.pick(name)
            self.assertIs(self.app.focusWidget(), self.field("path"))

    def test_fields_fit_their_settings(self):
        self.pick("iofault")
        self.assertIsInstance(self.field("device"), QComboBox)
        self.assertIsInstance(self.field("faulty"), QLineEdit)      # it has no annotation in this test
        self.pick("write")
        self.field("path").setText("/a.txt")
        self.field("text").setPlainText("one\ntwo")
        with mock.patch.object(gui, "confirm", return_value=True):
            self.press("Write file")
            self.assertTrue(wait(lambda: self.console.result == "Wrote one\ntwo", 3))

    def test_a_service_can_describe_itself(self):
        self.pick("launch")
        self.assertIn("Starts one app.", self.texts())
        self.assertEqual([self.field("appName").itemText(i) for i in range(2)], ["Editor", "Game"])
        self.assertIn("App name", self.texts())
        self.assertIsNotNone(self.window.menu.find("group:Apps"))
        with mock.patch.object(gui, "confirm", return_value=True) as ask:
            self.press("Start an app")
            self.assertTrue(self.shows("Started Editor"))
            self.assertEqual(ask.call_args.args[1], "Start it?")

    def test_typing_is_visible(self):
        self.pick("rm")
        style = self.app.style()
        self.assertEqual(style.pixelMetric(style.PixelMetric.PM_TextCursorWidth, None, self.field("path")), 2)
        self.pick("terminal")
        self.assertIs(self.app.focusWidget(), self.window.line)
        self.assertTrue(self.window.line.parentWidget().property("typing"))

    def test_terminal(self):
        self.pick("terminal")
        QTest.keyClicks(self.window.line, "ls /secret")
        self.key(Qt.Key.Key_Return)
        self.assertTrue(wait(lambda: "a.txt" in self.window.output.toPlainText(), 3))
        self.assertNotIn("/secret", self.window.output.toPlainText())       # only the name of the command
        self.key(Qt.Key.Key_Up)
        self.assertEqual(self.window.line.text(), "ls /secret")
        self.window.line.setText("passwd")
        with mock.patch.object(gui, "ask_password", side_effect=["demo", "new"]):
            self.key(Qt.Key.Key_Return)
            self.assertTrue(wait(lambda: self.window.pending == 0, 3))
        self.assertEqual(self.console.security.users["admin"][0], "new")
        self.window.line.setText("logout")
        self.key(Qt.Key.Key_Return)
        self.assertTrue(wait(lambda: self.window.view == "login", 3))
        self.assertEqual((self.window.output.toPlainText().count("ls"), self.window.line.earlier), (0, []))

    def test_text_is_never_read_as_html(self):
        self.window.open_page("ls")
        self.window.result_view.show_result([{"name": "<b>x</b>"}])
        self.window.result_view.findChildren(widgets.Grid)[-1].selectRow(0)
        self.assertTrue(self.shows("<b>x</b>"))
        self.assertTrue(all(label.textFormat() == Qt.TextFormat.PlainText for label in self.all(QLabel)
                            if label.text()))

    def test_process_sandbox(self):
        self.pick("Process Sync")
        panel = self.window.screens["Process Sync"]
        for _ in range(2):
            self.press("Create process")                        # adds 5 to a.txt
        wait(seconds=0.2)
        self.assertEqual(panel.sandbox.files["a.txt"], "0")     # nothing runs by itself
        panel.speed.setValue(230)
        self.press("Run")
        self.assertTrue(self.shows("WORK WAS LOST"))
        self.assertEqual(panel.sandbox.files["a.txt"], "5")
        self.assertIn("a.txt", panel.history.toPlainText())
        self.press("Start over")

        panel._edit("fly a.txt", 1)
        self.press("Create process")
        self.assertTrue(self.shows("not an instruction"))
        for program in ("lock a.txt\nlock b.txt", "lock b.txt\nlock a.txt"):
            panel._edit(program, 1)
            self.press("Create process")
        self.press("Run")
        self.assertTrue(self.shows("DEADLOCK"))
        panel.table.select(1)
        wait()
        self.assertFalse(self.button("Step").isEnabled())
        self.press("Kill")
        self.assertFalse(panel.sandbox.cycle())
        panel.name.setText("new.txt")
        self.press("Save file")                                 # also while it runs
        self.assertIn("new.txt", panel.sandbox.files)
        protect = panel.switches["protect"]
        QTest.mouseClick(protect, Qt.MouseButton.LeftButton)
        self.assertTrue(panel.sandbox.protect)
        self.assertIsInstance(protect, QCheckBox)
        sandbox = panel.sandbox
        self.press("Sign out")
        self.assertTrue(wait(lambda: sandbox.closed, 3))        # signing out ends its processes

    def test_a_table_keeps_the_selected_row(self):
        grid = widgets.Grid(["Name"])
        grid.fill([(1, ("a",), "#000000"), (2, ("b",), "#000000")])
        grid.select(2)
        grid.fill([(2, ("b2",), "#000000"), (3, ("c",), "#000000")])
        self.assertEqual((grid.selected(), grid.item(0, 0).text()), (2, "b2"))
        grid.fill([(3, ("c",), "#000000")])
        self.assertIsNone(grid.selected())


if __name__ == "__main__":
    unittest.main()
