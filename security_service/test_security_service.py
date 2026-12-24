"""Comprehensive unit and multithreading integration tests for SecurityService."""

from __future__ import annotations

import threading
import time
import unittest

from security_service import (
    AccountLockedError,
    AuthenticationError,
    PermissionDeniedError,
    SecurityAnomalyDetector,
    SecurityService,
    WeakPasswordError,
    assess_password_strength,
)
from security_service.password_utils import hash_password, verify_password
from security_service.permissions import (
    ACTION_TO_BIT,
    ADMIN_ONLY_KERNEL_ACTIONS,
    normalize_permissions,
    permissions_to_octal,
)


class TestPasswordAndPermissionsUtils(unittest.TestCase):
    def test_bcrypt_hash_salted_and_verified(self) -> None:
        h1 = hash_password("MyS3cure!Pass", rounds=4)
        h2 = hash_password("MyS3cure!Pass", rounds=4)
        self.assertNotEqual(h1, h2, "Salted hashes must differ for the same password.")
        self.assertTrue(verify_password("MyS3cure!Pass", h1))
        self.assertFalse(verify_password("WrongPass!", h1))

    def test_password_strength_assessment(self) -> None:
        weak = assess_password_strength("password123")
        strong = assess_password_strength("Afifi#OS_2026!Secure")
        self.assertEqual(weak.rating, "weak")
        self.assertEqual(strong.rating, "strong")
        self.assertGreater(strong.score, weak.score)

    def test_permission_normalization_formats(self) -> None:
        self.assertEqual(normalize_permissions("755"), "rwxr-xr-x")
        self.assertEqual(normalize_permissions("640"), "rw-r-----")
        self.assertEqual(normalize_permissions("rwx"), "rwxr-x---")
        self.assertEqual(normalize_permissions("rwxr-xr--"), "rwxr-xr--")
        self.assertEqual(permissions_to_octal("rwxr-x---"), "750")


class TestSecurityServiceCore(unittest.TestCase):
    def setUp(self) -> None:
        self.sec = SecurityService(
            db_path=":memory:",
            default_admin_user="admin",
            default_admin_password="Admin@123",
            max_failed_attempts=3,
            lockout_duration_sec=1.0,
            session_timeout_sec=10.0,
            monitor_interval_sec=0.2,
            bcrypt_rounds=4,
            start_monitor=True,
        )
        self.admin_sess = self.sec.sys_login("admin", "Admin@123")["session_id"]

    def tearDown(self) -> None:
        self.sec.shutdown()

    def test_login_logout_whoami(self) -> None:
        info = self.sec.sys_get_current_user(self.admin_sess)
        self.assertEqual(info["username"], "admin")
        self.assertEqual(info["role"], "admin")

        self.assertTrue(self.sec.sys_logout(self.admin_sess))
        with self.assertRaises(AuthenticationError):
            self.sec.sys_get_current_user(self.admin_sess)

    def test_user_lifecycle_and_password_change(self) -> None:
        self.sec.sys_create_user(self.admin_sess, "aya", "Aya@Pass1", role="user")
        aya_sess = self.sec.sys_login("aya", "Aya@Pass1")["session_id"]

        # Non-admin cannot create users
        with self.assertRaises(PermissionDeniedError):
            self.sec.sys_create_user(aya_sess, "hacker", "Pass@123", role="admin")

        # User can change own password
        self.sec.sys_change_password(aya_sess, "Aya@Pass1", "NewAya#2026")
        with self.assertRaises(AuthenticationError):
            self.sec.sys_login("aya", "Aya@Pass1")
        aya_sess2 = self.sec.sys_login("aya", "NewAya#2026")["session_id"]
        self.assertEqual(self.sec.sys_get_current_user(aya_sess2)["username"], "aya")

        # Admin deletes user -> active sessions immediately invalidated
        self.sec.sys_delete_user(self.admin_sess, "aya")
        with self.assertRaises(AuthenticationError):
            self.sec.sys_get_current_user(aya_sess2)

    def test_cannot_delete_last_admin(self) -> None:
        with self.assertRaises(PermissionDeniedError):
            self.sec.sys_delete_user(self.admin_sess, "admin")

    def test_weak_password_policy_when_enabled(self) -> None:
        strict_sec = SecurityService(
            db_path=":memory:",
            bcrypt_rounds=4,
            enforce_password_strength=True,
            start_monitor=False,
        )
        try:
            admin_sid = strict_sec.sys_login("admin", "Admin@123")["session_id"]
            with self.assertRaises(WeakPasswordError):
                strict_sec.sys_create_user(admin_sid, "bob", "123456", role="user")
            self.assertTrue(strict_sec.sys_create_user(admin_sid, "bob", "Bob#Str0ng!26", role="user"))
        finally:
            strict_sec.shutdown()

    def test_bruteforce_lockout_and_auto_unlock(self) -> None:
        self.sec.sys_create_user(self.admin_sess, "joe", "Joe@Pass1", role="user")

        # 2 failed logins -> AuthenticationError
        for _ in range(2):
            with self.assertRaises(AuthenticationError):
                self.sec.sys_login("joe", "wrong")

        # 3rd failed login -> AccountLockedError
        with self.assertRaises(AccountLockedError):
            self.sec.sys_login("joe", "wrong")

        # Even correct password fails while locked
        with self.assertRaises(AccountLockedError):
            self.sec.sys_login("joe", "Joe@Pass1")

        # Wait for background SecurityMonitorThread to auto-unlock (lockout=1.0s)
        time.sleep(1.3)
        session = self.sec.sys_login("joe", "Joe@Pass1")
        self.assertEqual(session["username"], "joe")

    def test_file_management_integration_aya(self) -> None:
        self.sec.sys_create_user(self.admin_sess, "aya", "Aya@Pass1", role="user")
        self.sec.sys_create_user(self.admin_sess, "habiba", "Hab@Pass1", role="user")
        self.sec.sys_create_user(self.admin_sess, "visitor", "Vis@Pass1", role="guest")

        aya_sid = self.sec.sys_login("aya", "Aya@Pass1")["session_id"]
        habiba_sid = self.sec.sys_login("habiba", "Hab@Pass1")["session_id"]
        guest_sid = self.sec.sys_login("visitor", "Vis@Pass1")["session_id"]

        # Aya creates a file inside her home dir
        path = "/home/aya/report.txt"
        self.assertTrue(self.sec.sys_check_permission(aya_sid, path, "create"))
        self.assertTrue(self.sec.sys_register_resource(aya_sid, path, permissions="740"))

        # Owner (Aya) can read/write/delete
        self.assertTrue(self.sec.sys_check_permission(aya_sid, path, "read"))
        self.assertTrue(self.sec.sys_check_permission(aya_sid, path, "write"))

        # Standard user (Habiba) can read (4) but NOT write or delete
        self.assertTrue(self.sec.sys_check_permission(habiba_sid, path, "read"))
        with self.assertRaises(PermissionDeniedError):
            self.sec.sys_check_permission(habiba_sid, path, "write")
        with self.assertRaises(PermissionDeniedError):
            self.sec.sys_check_permission(habiba_sid, path, "delete")

        # Guest cannot even read (0)
        with self.assertRaises(PermissionDeniedError):
            self.sec.sys_check_permission(guest_sid, path, "read")

        # Aya chmods file to allow guest read (744)
        self.sec.sys_chmod(aya_sid, path, "744")
        self.assertTrue(self.sec.sys_check_permission(guest_sid, path, "read"))

        # Rename sync (Aya's 2-arg call style)
        new_path = "/home/aya/final_report.txt"
        self.assertTrue(self.sec.sys_rename_resource(path, new_path))
        self.assertTrue(self.sec.sys_check_permission(guest_sid, new_path, "read"))

        # Delete sync
        self.assertTrue(self.sec.sys_remove_resource(new_path))

    def test_cpu_memory_io_hooks_layan_habiba_youmna(self) -> None:
        self.sec.sys_create_user(self.admin_sess, "user1", "Usr@Pass1", role="user")
        user_sid = self.sec.sys_login("user1", "Usr@Pass1")["session_id"]

        # Layan (CPU/IPC): non-admin cannot kill system processes
        with self.assertRaises(PermissionDeniedError):
            self.sec.sys_check_permission(user_sid, "process", "kill")
        self.assertTrue(self.sec.sys_check_permission(self.admin_sess, "process", "kill"))

        # Habiba (Memory): admin-only force clear
        with self.assertRaises(PermissionDeniedError):
            self.sec.sys_require_role(user_sid, "admin")
        self.assertTrue(self.sec.sys_require_role(self.admin_sess, "admin"))

        # Youmna (I/O): user can access printer, only admin can reset/mount
        self.assertTrue(self.sec.sys_check_permission(user_sid, "printer0", "access"))
        with self.assertRaises(PermissionDeniedError):
            self.sec.sys_check_permission(user_sid, "printer0", "reset")
        self.assertTrue(self.sec.sys_check_permission(self.admin_sess, "printer0", "reset"))

    def test_all_admin_kernel_actions_are_valid(self) -> None:
        self.sec.sys_create_user(self.admin_sess, "user1", "Usr@Pass1", role="user")
        user_sid = self.sec.sys_login("user1", "Usr@Pass1")["session_id"]

        for subsystem, actions in ADMIN_ONLY_KERNEL_ACTIONS.items():
            for action in actions:
                self.assertIn(
                    action,
                    ACTION_TO_BIT,
                    f"Action '{action}' in subsystem '{subsystem}' missing from ACTION_TO_BIT.",
                )
                self.assertTrue(self.sec.sys_check_permission(self.admin_sess, subsystem, action))
                with self.assertRaises(PermissionDeniedError):
                    self.sec.sys_check_permission(user_sid, subsystem, action)

        # Explicitly check unregistered device lock/unlock guards
        for dev_action in ("lock", "unlock"):
            self.assertTrue(self.sec.sys_check_permission(self.admin_sess, "printer0", dev_action))
            with self.assertRaises(PermissionDeniedError):
                self.sec.sys_check_permission(user_sid, "printer0", dev_action)

    def test_session_inactivity_expiration(self) -> None:
        short_sec = SecurityService(
            db_path=":memory:",
            session_timeout_sec=0.4,
            monitor_interval_sec=0.1,
            bcrypt_rounds=4,
            start_monitor=True,
        )
        try:
            sid = short_sec.sys_login("admin", "Admin@123")["session_id"]
            time.sleep(0.6)
            with self.assertRaises(AuthenticationError):
                short_sec.sys_get_current_user(sid)
        finally:
            short_sec.shutdown()


class TestMultithreadingAndAIMonitor(unittest.TestCase):
    def test_concurrent_threads_with_injected_lock_ahmed(self) -> None:
        # Simulate Ahmed passing a custom shared kernel lock
        custom_kernel_lock = threading.RLock()
        sec = SecurityService(
            db_path=":memory:",
            lock=custom_kernel_lock,
            bcrypt_rounds=4,
            start_monitor=False,
        )
        try:
            admin_sid = sec.sys_login("admin", "Admin@123")["session_id"]
            sec.sys_create_user(admin_sid, "worker", "Work@1234", role="user")
            worker_sid = sec.sys_login("worker", "Work@1234")["session_id"]

            errors: list[Exception] = []

            def worker_task(idx: int) -> None:
                try:
                    fpath = f"/home/worker/file_{idx}.txt"
                    sec.sys_register_resource(worker_sid, fpath, permissions="750")
                    for _ in range(5):
                        sec.sys_check_permission(worker_sid, fpath, "read")
                        sec.sys_check_permission(worker_sid, fpath, "write")
                    sec.sys_remove_resource(fpath, session_id=worker_sid)
                except Exception as exc:
                    errors.append(exc)

            threads = [threading.Thread(target=worker_task, args=(i,)) for i in range(15)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()

            self.assertEqual(errors, [], f"Concurrent threads encountered errors: {errors}")
            logs = sec.sys_get_security_logs(admin_sid, limit=200)
            self.assertGreaterEqual(len(logs), 150)
        finally:
            sec.shutdown()

    def test_ai_detector_evaluation_metrics(self) -> None:
        detector = SecurityAnomalyDetector().fit_default()
        metrics = detector.evaluate_simulation()
        self.assertGreaterEqual(metrics["precision"], 0.90, f"Low precision: {metrics}")
        self.assertGreaterEqual(metrics["recall"], 0.90, f"Low recall: {metrics}")
        self.assertGreaterEqual(metrics["f1_score"], 0.90, f"Low F1: {metrics}")

    def test_realtime_ai_monitor_blocks_privilege_escalation_attack(self) -> None:
        sec = SecurityService(
            db_path=":memory:",
            bcrypt_rounds=4,
            max_failed_attempts=10,
            lockout_duration_sec=60.0,
            start_monitor=True,
            enable_ai_monitor=True,
            ai_auto_lock=True,
        )
        try:
            admin_sid = sec.sys_login("admin", "Admin@123")["session_id"]
            sec.sys_create_user(admin_sid, "attacker", "Att@ck123", role="user")
            atk_sid = sec.sys_login("attacker", "Att@ck123")["session_id"]

            # Simulate rapid unauthorized access burst across restricted kernel/system paths
            restricted_targets = [
                ("/system/kernel.cfg", "write"),
                ("/system/shadow.db", "delete"),
                ("process", "kill"),
                ("memory", "clear"),
                ("disk0", "reset"),
                ("/system/boot.ini", "write"),
            ]
            for target, act in restricted_targets:
                try:
                    sec.sys_check_permission(atk_sid, target, act)
                except (PermissionDeniedError, AccountLockedError, AuthenticationError):
                    pass

            # Give the background AI thread a moment to consume the queue and mitigate
            deadline = time.time() + 3.0
            alerts = []
            while time.time() < deadline:
                alerts = sec._ai_monitor.get_alerts()
                if alerts:
                    break
                time.sleep(0.05)

            self.assertGreaterEqual(len(alerts), 1, "AI monitor should detect privilege-escalation burst.")
            self.assertEqual(alerts[0]["username"], "attacker")

            # Attacker's session must now be revoked / locked by AI mitigation
            with self.assertRaises(AuthenticationError):
                sec.sys_get_current_user(atk_sid)

            # Audit logs should contain AI_ANOMALY_ALERT
            ai_logs = sec.sys_get_security_logs(admin_sid, event_type="AI_ANOMALY_ALERT")
            self.assertGreaterEqual(len(ai_logs), 1)
        finally:
            sec.shutdown()

    def test_ai_monitor_ignores_successful_folder_copy_burst_aya(self) -> None:
        sec = SecurityService(
            db_path=":memory:",
            bcrypt_rounds=4,
            start_monitor=True,
            enable_ai_monitor=True,
            ai_auto_lock=True,
        )
        try:
            admin_sid = sec.sys_login("admin", "Admin@123")["session_id"]
            sec.sys_create_user(admin_sid, "aya", "Aya@2026!", role="user")
            aya_sid = sec.sys_login("aya", "Aya@2026!")["session_id"]

            # Simulate copying 15 files rapidly as both admin and Aya (45+ successful events each)
            for i in range(15):
                src_a = f"/shared/src_{i}.txt"
                dst_a = f"/shared/dst_{i}.txt"
                sec.sys_check_permission(admin_sid, src_a, "read")
                sec.sys_check_permission(admin_sid, dst_a, "create")
                sec.sys_register_resource(admin_sid, dst_a, permissions="755")

                src_u = f"/home/aya/src_{i}.txt"
                dst_u = f"/home/aya/dst_{i}.txt"
                sec.sys_check_permission(aya_sid, src_u, "read")
                sec.sys_check_permission(aya_sid, dst_u, "create")
                sec.sys_register_resource(aya_sid, dst_u, permissions="750")

            time.sleep(0.4)
            self.assertEqual(sec._ai_monitor.get_alerts(), [])
            self.assertEqual(sec.sys_get_current_user(admin_sid)["username"], "admin")
            self.assertEqual(sec.sys_get_current_user(aya_sid)["username"], "aya")
            users = {u["username"]: u for u in sec.sys_list_users(admin_sid)}
            self.assertFalse(users["admin"]["is_locked"])
            self.assertFalse(users["aya"]["is_locked"])
        finally:
            sec.shutdown()

    def test_ai_monitor_tolerates_normal_permission_denials_in_demo(self) -> None:
        sec = SecurityService(
            db_path=":memory:",
            bcrypt_rounds=4,
            start_monitor=True,
            enable_ai_monitor=True,
            ai_auto_lock=True,
        )
        try:
            admin_sid = sec.sys_login("admin", "Admin@123")["session_id"]
            sec.sys_create_user(admin_sid, "student", "Stud@1234", role="user")
            student_sid = sec.sys_login("student", "Stud@1234")["session_id"]

            # 3 occasional permission-denied mistakes within 1 second should NOT kick user out
            for target, act in [
                ("/system/config.sys", "write"),
                ("process", "kill"),
                ("memory", "clear"),
            ]:
                with self.assertRaises(PermissionDeniedError):
                    sec.sys_check_permission(student_sid, target, act)

            time.sleep(0.4)
            self.assertEqual(sec._ai_monitor.get_alerts(), [])
            self.assertEqual(sec.sys_get_current_user(student_sid)["username"], "student")
            users = {u["username"]: u for u in sec.sys_list_users(admin_sid)}
            self.assertFalse(users["student"]["is_locked"])
        finally:
            sec.shutdown()

    def test_ai_monitor_auto_lock_false_keeps_session_alive(self) -> None:
        sec = SecurityService(
            db_path=":memory:",
            bcrypt_rounds=4,
            max_failed_attempts=10,
            lockout_duration_sec=60.0,
            start_monitor=True,
            enable_ai_monitor=True,
            ai_auto_lock=False,
        )
        try:
            admin_sid = sec.sys_login("admin", "Admin@123")["session_id"]
            sec.sys_create_user(admin_sid, "probe", "Probe@123", role="user")
            probe_sid = sec.sys_login("probe", "Probe@123")["session_id"]

            restricted_targets = [
                ("/system/kernel.cfg", "write"),
                ("/system/shadow.db", "delete"),
                ("process", "kill"),
                ("memory", "clear"),
                ("disk0", "reset"),
                ("/system/boot.ini", "write"),
            ]
            for target, act in restricted_targets:
                with self.assertRaises(PermissionDeniedError):
                    sec.sys_check_permission(probe_sid, target, act)

            deadline = time.time() + 3.0
            alerts = []
            while time.time() < deadline:
                alerts = sec._ai_monitor.get_alerts()
                if alerts:
                    break
                time.sleep(0.05)

            self.assertGreaterEqual(len(alerts), 1, "AI alert should still be logged.")
            # Alert-only mode: session must stay alive and account must NOT be locked
            self.assertEqual(sec.sys_get_current_user(probe_sid)["username"], "probe")
            users = {u["username"]: u for u in sec.sys_list_users(admin_sid)}
            self.assertFalse(users["probe"]["is_locked"])
            ai_logs = sec.sys_get_security_logs(admin_sid, event_type="AI_ANOMALY_ALERT")
            self.assertGreaterEqual(len(ai_logs), 1)
            self.assertIn("revoked=False", ai_logs[0]["details"])
            self.assertIn("locked=False", ai_logs[0]["details"])
        finally:
            sec.shutdown()

    def test_path_traversal_and_input_limits(self) -> None:
        sec = SecurityService(
            db_path=":memory:",
            bcrypt_rounds=4,
            start_monitor=False,
        )
        try:
            admin_sid = sec.sys_login("admin", "Admin@123")["session_id"]
            sec.sys_create_user(admin_sid, "aya", "Aya@Pass1", role="user")
            aya_sid = sec.sys_login("aya", "Aya@Pass1")["session_id"]

            # Path traversal must collapse before checking permissions
            with self.assertRaises(PermissionDeniedError):
                sec.sys_check_permission(aya_sid, "/home/aya/../../system/config.sys", "write")
            with self.assertRaises(PermissionDeniedError):
                sec.sys_check_permission(aya_sid, "/home/x/../../etc", "write")

            # Relative '..' rejected with a clean ValueError
            with self.assertRaises(ValueError):
                sec.sys_check_permission(aya_sid, "../etc/passwd", "read")

            # Oversized password (>72 bytes) and oversized resource (>256 chars) rejected cleanly
            with self.assertRaises(ValueError):
                sec.sys_create_user(admin_sid, "longpw", "A" * 100, role="user")
            with self.assertRaises(ValueError):
                sec.sys_check_permission(aya_sid, "/" + "a" * 300, "read")
        finally:
            sec.shutdown()

    def test_ephemeral_process_resources_stay_in_memory_only(self) -> None:
        import os
        import tempfile

        with tempfile.TemporaryDirectory() as d:
            db = os.path.join(d, "eph.db")
            sec = SecurityService(db_path=db, bcrypt_rounds=4, start_monitor=False)
            try:
                admin_sid = sec.sys_login("admin", "Admin@123")["session_id"]
                sec.sys_create_user(admin_sid, "runner", "Run@1234", role="user")
                runner_sid = sec.sys_login("runner", "Run@1234")["session_id"]

                proc_res = "process:boot1-42"
                self.assertTrue(sec.sys_register_resource(runner_sid, proc_res, "rwx------"))
                self.assertTrue(sec.sys_check_permission(runner_sid, proc_res, "kill"))
                # Must NOT exist in SQLite resources table
                self.assertIsNone(sec._storage.get_resource(proc_res))
                # Must NOT pollute persistent lsres list
                paths = [r["resource_path"] for r in sec.sys_list_resources(runner_sid)]
                self.assertNotIn(proc_res, paths)
                self.assertTrue(sec.sys_remove_resource(proc_res))
            finally:
                sec.shutdown()

    def test_subscribers_called_without_holding_lock(self) -> None:
        sec = SecurityService(db_path=":memory:", bcrypt_rounds=4, start_monitor=False)
        try:
            lock_acquired = threading.Event()
            callback_ran = threading.Event()

            def subscriber(event: dict) -> None:
                if event.get("event_type") != "PERMISSION_GRANTED":
                    return
                callback_ran.set()

                def probe_lock() -> None:
                    got = sec._lock.acquire(timeout=0.5)
                    if got:
                        lock_acquired.set()
                        sec._lock.release()

                t = threading.Thread(target=probe_lock)
                t.start()
                t.join(timeout=1.0)

            sec.subscribe_events(subscriber)
            admin_sid = sec.sys_login("admin", "Admin@123")["session_id"]
            sec.sys_check_permission(admin_sid, "/shared", "read")
            self.assertTrue(callback_ran.is_set(), "Subscriber should have been called.")
            self.assertTrue(lock_acquired.is_set(), "sec._lock must NOT be held during subscriber callback.")
        finally:
            sec.shutdown()

    def test_hot_path_latency_under_1ms(self) -> None:
        import os
        import tempfile

        with tempfile.TemporaryDirectory() as d:
            db = os.path.join(d, "bench.db")
            sec = SecurityService(db_path=db, bcrypt_rounds=4, start_monitor=False)
            try:
                sid = sec.sys_login("admin", "Admin@123")["session_id"]
                sec.sys_create_user(sid, "u1", "Pass@1234", role="user")
                usid = sec.sys_login("u1", "Pass@1234")["session_id"]
                sec.sys_register_resource(usid, "/home/u1/doc.txt", "rwxr-x---")

                n = 100
                t0 = time.perf_counter()
                for _ in range(n):
                    sec.sys_get_current_user(usid)
                self.assertLess((time.perf_counter() - t0) * 1000 / n, 1.0)

                t0 = time.perf_counter()
                for _ in range(n):
                    sec.sys_check_permission(usid, "/home/u1/doc.txt", "read")
                self.assertLess((time.perf_counter() - t0) * 1000 / n, 1.0)

                t0 = time.perf_counter()
                for i in range(n):
                    sec.sys_register_resource(usid, f"process:bench-{i}", "rwx------")
                self.assertLess((time.perf_counter() - t0) * 1000 / n, 1.0)

                t0 = time.perf_counter()
                for i in range(n):
                    sec.sys_remove_resource(f"process:bench-{i}")
                self.assertLess((time.perf_counter() - t0) * 1000 / n, 1.0)
            finally:
                sec.shutdown()

    def test_ai_monitor_alert_only_on_slow_permission_denials(self) -> None:
        sec = SecurityService(
            db_path=":memory:",
            bcrypt_rounds=4,
            start_monitor=True,
            enable_ai_monitor=True,
            ai_auto_lock=True,
        )
        try:
            admin_sid = sec.sys_login("admin", "Admin@123")["session_id"]
            sec.sys_create_user(admin_sid, "slowpoke", "Slow@1234", role="user")
            sid = sec.sys_login("slowpoke", "Slow@1234")["session_id"]

            # 4 permission denials spread beyond the 10s burst window -> alert-only, NOT locked
            now = time.time()
            monitor = sec._ai_monitor
            for idx, ts in enumerate([now - 50, now - 35, now - 20, now - 1]):
                monitor.process_event({
                    "timestamp": ts,
                    "event_type": "PERMISSION_DENIED",
                    "username": "slowpoke",
                    "session_id": sid,
                    "resource": f"/system/file_{idx}.cfg",
                    "action": "write",
                    "success": False,
                    "details": "Denied",
                })

            # Session must still work and account must remain unlocked
            self.assertEqual(sec.sys_get_current_user(sid)["username"], "slowpoke")
            users = {u["username"]: u for u in sec.sys_list_users(admin_sid)}
            self.assertFalse(users["slowpoke"]["is_locked"])
        finally:
            sec.shutdown()


if __name__ == "__main__":
    unittest.main(verbosity=2)
