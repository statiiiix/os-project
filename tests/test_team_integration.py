"""All services loaded together, on the real security module."""
import os
import tempfile
import time
import unittest

_TEMP = tempfile.TemporaryDirectory()
os.environ["OS_SECURITY_DB"] = os.path.join(_TEMP.name, "security.db")

import file_management  # noqa: E402
import security  # noqa: E402
import team_services  # noqa: E402
from gui.core import Console  # noqa: E402

PASSWORD = "Str0ng!Pass#77"
# These bring their own titles and help, through console.describe. Their text is not in gui/catalog.py.
DESCRIBE_THEMSELVES = {"cpu_scheduling_ipc", "memory_management", "file_management", "process_sync_ai", "security"}


class TeamIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        file_management.STORAGE_FOLDER = os.path.join(_TEMP.name, "storage")
        cls.console = Console(security)
        team_services.register(cls.console)
        cls.login("admin", "Admin@123")
        cls.console.invoke("adduser", {"username": "student", "password": PASSWORD})
        cls.console.invoke("logout", {})

    @classmethod
    def login(cls, username, password):
        cls.console.invoke("login", {"username": username, "password": password})

    def tearDown(self):
        if self.console.session_id is not None:
            self.console.invoke("logout", {})

    def commands_in_catalog(self):
        return {name: command for name, command in self.console.commands.items()
                if command.function.__module__ not in DESCRIBE_THEMSELVES}

    def run_line(self, line):
        return self.console.line(line, lambda label: "")

    def test_one_session_uses_every_service(self):
        self.login("student", PASSWORD)
        self.run_line("touch /home/student/a.txt")
        self.run_line("write /home/student/a.txt 'hello team'")
        self.assertEqual(self.run_line("cat /home/student/a.txt"), "hello team")
        self.assertIn("Completed", self.run_line("io disk0 write 64"))
        self.run_line('spawn "read a.txt; add 5; write a.txt" 2')
        self.assertIn("RESULT: OK", self.run_line("run"))
        self.assertEqual(self.run_line("cat /home/student/my-files/a.txt"), "10")

    def test_sandbox_notices_files_changed_in_the_terminal(self):
        self.login("admin", "Admin@123")
        self.run_line('spawn "read a.txt; check a.txt"')
        self.run_line("run 1")
        self.run_line("write /home/admin/my-files/a.txt 99")
        self.assertIn("RESULT: PROBLEM", self.run_line("run"))

    def test_guests_can_use_the_sandbox_without_creating_files(self):
        self.login("admin", "Admin@123")
        self.console.invoke("adduser", {"username": "visitor", "password": PASSWORD, "role": "guest"})
        self.console.invoke("logout", {})
        self.login("visitor", PASSWORD)
        self.run_line('spawn "read a.txt; add 5; write a.txt"')
        self.assertIn("RESULT: OK", self.run_line("run"))

    def test_security_protects_files(self):
        self.login("student", PASSWORD)
        with self.assertRaises(Exception):
            self.run_line("touch /system/x.txt")

    def test_copying_a_folder_does_not_lock_the_account(self):
        self.login("student", PASSWORD)
        self.run_line("mkdir /home/student/docs")
        for i in range(8):
            self.run_line(f"touch /home/student/docs/{i}.txt")
        self.run_line("cp /home/student/docs /home/student/copy")
        time.sleep(1)  # the AI monitor works in the background
        self.assertIn("7.txt", self.run_line("ls /home/student/copy"))

    def test_io_fault_is_admin_only(self):
        self.login("student", PASSWORD)
        with self.assertRaises(PermissionError):
            self.run_line("iofault disk0 true")
        import io_service
        with self.assertRaises(PermissionError):
            io_service.sys_io_fault(self.console.session_id, "disk0", True)

    def test_io_fault_and_recovery(self):
        self.login("admin", "Admin@123")
        self.run_line("iofault net0 true")
        with self.assertRaises(OSError):
            self.run_line("io net0 read 8")
        self.run_line("iofault net0 false")
        self.assertIn("Completed", self.run_line("io net0 read 8"))

    def test_io_scheduler_reaches_every_device(self):
        self.login("admin", "Admin@123")
        import io_service
        for mode in ("SSTF", "FCFS", "AI"):
            self.assertIn(mode, self.run_line(f"iosched {mode}"))
            self.assertEqual({device.config.schedule_policy for device in io_service._manager.devices.values()}, {mode})
        with self.assertRaises(ValueError):
            self.run_line("iosched wrong")

    def finish_app(self, name, copies=1):
        """Run an app to its end and return the new lines of What's happening."""
        import cpu_scheduling_ipc as kernel
        last = max((event["id"] for event in kernel.kernel.events), default=0)
        self.run_line(f'launch "{name}" {copies}')
        self.assertTrue(kernel.kernel.waitUntilAllFinished(30), name)
        return [event for event in kernel.kernel.events if event["id"] > last]

    def test_apps_reach_the_team_devices(self):
        self.login("student", PASSWORD)
        for name in ("Text editor", "Web browser", "Print job", "Backup"):
            events = self.finish_app(name)
            self.assertFalse([e["text"] for e in events if "I/O error" in e["text"]], name)

    def test_apps_wait_for_memory_and_give_it_back(self):
        import memory_management
        self.login("student", PASSWORD)
        events = self.finish_app("Memory hog", 3)
        self.assertTrue(any("is waiting: needs 600 KB" in e["text"] for e in events))
        self.assertTrue(any("got its 600 KB" in e["text"] for e in events))
        self.finish_app("Forgetful app")
        self.assertEqual(memory_management.manager.snapshot()["used"], 0)

    def test_every_command_has_a_readable_name(self):
        from gui.catalog import TITLES
        self.assertEqual(set(self.commands_in_catalog()) - set(TITLES), set())

    def test_every_setting_is_explained(self):
        from gui.catalog import ABOUT
        from gui.glossary import CHOICES, FIELDS
        from security_service.permissions import ACTION_TO_BIT
        import io_service
        for name, command in self.commands_in_catalog().items():
            self.assertIn(name, ABOUT)
            for field in command.fields:
                self.assertIn(field.name, FIELDS, f"{name} {field.name}")
                if field.name in CHOICES and field.default is not field.empty:
                    self.assertIn(field.default, CHOICES[field.name])
        self.assertLessEqual(set(CHOICES["action"]), set(ACTION_TO_BIT))
        self.assertEqual(CHOICES["device"], list(io_service._manager.devices))

    def test_every_result_is_explained(self):
        from gui.glossary import FIELDS
        self.login("admin", "Admin@123")
        self.console.invoke("io", {"device": "disk0", "operation": "read", "size_kb": "8"})
        request_id = self.console.result["request_id"]
        for name, values in {"whoami": {}, "seclogs": {}, "users": {}, "lsres": {}, "pwcheck": {"password": "abc"},
                             "aieval": {}, "simattack": {}, "iodevs": {}, "iostat": {"request_id": request_id},
                             "iolog": {}, "iometrics": {}}.items():
            self.console.invoke(name, values)
            result = self.console.result
            for record in result if isinstance(result, list) else [result]:
                self.assertEqual(set(record) - set(FIELDS), set(), name)

    def test_help_explains_one_command(self):
        self.login("admin", "Admin@123")
        self.assertIn("0 means forever", self.run_line("help spawn"))

    def test_help_and_results_are_readable(self):
        self.login("admin", "Admin@123")
        self.assertIn("Check permission", self.run_line("help"))
        users = self.run_line("users")
        self.assertIn("Username", users)
        self.assertNotIn("{", users)

    def test_every_panel_works_and_its_buttons_exist(self):
        self.assertEqual(
            set(self.console.panels),
            {"CPUs", "Apps running", "My files", "Files", "Locks", "AI monitor", "Security", "Memory", "Memory map"},
        )
        for username, password in (("admin", "Admin@123"), ("student", PASSWORD)):
            self.login(username, password)
            self.run_line('launch "Text editor" 2')
            for title, panel in self.console.panels.items():
                content = panel(self.console.session_id)
                self.assertTrue(content, title)
                for row in content if isinstance(content, list) else []:
                    for text, command, values in row.get("_actions", []):
                        self.assertIn(command, self.console.available_commands(), title)
                        fields = {field.name for field in self.console.commands[command].fields}
                        self.assertLessEqual(set(values), fields, title)
            self.run_line("killall")
            events = [e for feed in self.console.feeds for e in feed(self.console.session_id, 0)]
            self.assertTrue(any("Text editor" in event["text"] for event in events))
            self.console.invoke("logout", {})

    def test_password_attack_button_locks_test_user_only(self):
        self.login("student", PASSWORD)
        result = self.run_line("password_attack")
        self.assertIn("sara", result)
        self.assertIn("locked", result.lower())
        # Caller session stays alive
        self.assertIn("student", self.run_line("whoami"))

    def test_apps_take_turns_on_one_file(self):
        self.login("student", PASSWORD)
        self.run_line("filefight")
        import cpu_scheduling_ipc
        self.assertTrue(cpu_scheduling_ipc.kernel.waitUntilAllFinished(30))
        text = self.run_line("cat 'shared document.txt'")
        self.assertEqual((text.count("First line"), text.count("Last line")), (10, 10))

    def test_io_needs_a_valid_session(self):
        import io_service
        with self.assertRaises(Exception):
            io_service.sys_io_devices("forged")


if __name__ == "__main__":
    unittest.main()
