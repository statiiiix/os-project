"""Interactive CLI Demo for the OS Security Service (Afifi).

Run with:
    python -m security_service.demo_cli

Demonstrates:
- All CLI/GUI system calls for Joe (`login`, `logout`, `whoami`, `adduser`,
  `deluser`, `passwd`, `chmod`, `lsres`, `seclogs`)
- File permission checks for Aya (`sim-file`)
- Real-time AI Anomaly Detection & Evaluation for Ahmed (`sim-attack`, `ai-eval`)
"""

from __future__ import annotations

import datetime
import shlex
import time

from security_service import (
    AccountLockedError,
    AuthenticationError,
    PermissionDeniedError,
    SecurityAnomalyDetector,
    SecurityError,
    SecurityService,
)


HELP_TEXT = """
Available Commands:
  login <user> <pass>             Log in and store active session_id
  logout                          Log out current session
  whoami                          Show active user, role, and session info
  users                           [Admin] List all user accounts
  adduser <user> <pass> [role]    [Admin] Create user (role: admin|user|guest)
  deluser <user>                  [Admin] Delete a user account
  role <user> <new_role>          [Admin] Change a user's role
  unlock <user>                   [Admin] Unlock a locked account
  passwd <old> <new>              Change your own password
  pwcheck <password>              Evaluate password strength score
  mkfile <path> [perms]           Register a file resource (e.g. mkfile /home/aya/a.txt 740)
  chmod <path> <perms>            Change permissions (e.g. 755, rwxr-xr--, rwx)
  lsres                           List registered resources & permissions
  sim-file <path> <action>        Simulate Aya's File Mgmt permission check
  sim-sys <resource> <action>     Simulate CPU/Memory/I/O check (e.g. process kill, memory clear)
  seclogs [limit]                 [Admin] View recent security audit logs
  sim-attack                      Simulate a rapid privilege-escalation burst to trigger AI monitor
  ai-eval                         Run AI Isolation Forest simulation metrics (Precision/Recall/F1)
  help                            Show this help menu
  exit                            Quit demo
""".strip()


def run_demo() -> None:
    print("=" * 66)
    print("  OS Security Service Demo (Service #12 - Afifi) + AI Monitor")
    print("=" * 66)
    print("Default Admin: username='admin', password='Admin@123'")
    print("Type 'help' for commands.\n")

    session_id: str | None = None

    def on_live_event(event: dict) -> None:
        if event.get("event_type") == "AI_ANOMALY_ALERT":
            print(f"\n[!!! LIVE AI ALERT !!!] {event['details']}")

    with SecurityService(
        db_path=":memory:",
        bcrypt_rounds=6,
        enable_ai_monitor=True,
        ai_auto_lock=True,
    ) as sec:
        sec.subscribe_events(on_live_event)
        # Seed a sample regular user & guest for quick testing
        boot_admin = sec.sys_login("admin", "Admin@123")["session_id"]
        sec.sys_create_user(boot_admin, "aya", "Aya@2026!", role="user")
        sec.sys_create_user(boot_admin, "guest", "Guest@2026!", role="guest")
        sec.sys_logout(boot_admin)
        print("Demo accounts ready: admin (Admin@123), aya (Aya@2026!), guest (Guest@2026!)\n")

        while True:
            prompt_user = "not-logged-in"
            if session_id:
                try:
                    u = sec.sys_get_current_user(session_id)
                    prompt_user = f"{u['username']}({u['role']})"
                except SecurityError:
                    session_id = None

            try:
                raw = input(f"os-sec [{prompt_user}]> ").strip()
            except (EOFError, KeyboardInterrupt):
                print("\nShutting down Security Service...")
                break

            if not raw:
                continue

            try:
                parts = shlex.split(raw)
            except ValueError as exc:
                print(f"Parse error: {exc}")
                continue

            cmd, args = parts[0].lower(), parts[1:]

            try:
                if cmd in {"exit", "quit"}:
                    break
                elif cmd == "help":
                    print(HELP_TEXT)
                elif cmd == "login" and len(args) == 2:
                    res = sec.sys_login(args[0], args[1])
                    session_id = res["session_id"]
                    print(f"Logged in as '{res['username']}' ({res['role']}). Session: {session_id[:12]}...")
                elif cmd == "logout":
                    if session_id and sec.sys_logout(session_id):
                        print("Logged out.")
                    else:
                        print("No active session.")
                    session_id = None
                elif cmd == "whoami":
                    info = sec.sys_get_current_user(session_id or "")
                    print(f"User: {info['username']} | Role: {info['role']} | Session: {info['session_id'][:12]}...")
                elif cmd == "users":
                    for u in sec.sys_list_users(session_id or ""):
                        status = "LOCKED" if u["is_locked"] else "ACTIVE"
                        print(f"  - {u['username']:<12} role={u['role']:<6} status={status} fails={u['failed_attempts']}")
                elif cmd == "adduser" and len(args) in {2, 3}:
                    role = args[2] if len(args) == 3 else "user"
                    sec.sys_create_user(session_id or "", args[0], args[1], role=role)
                    print(f"Created user '{args[0]}' ({role}) with home '/home/{args[0]}'.")
                elif cmd == "deluser" and len(args) == 1:
                    sec.sys_delete_user(session_id or "", args[0])
                    print(f"Deleted user '{args[0]}'.")
                elif cmd == "role" and len(args) == 2:
                    sec.sys_change_role(session_id or "", args[0], args[1])
                    print(f"Changed '{args[0]}' role to '{args[1]}'.")
                elif cmd == "unlock" and len(args) == 1:
                    sec.sys_unlock_user(session_id or "", args[0])
                    print(f"Unlocked account '{args[0]}'.")
                elif cmd == "passwd" and len(args) == 2:
                    sec.sys_change_password(session_id or "", args[0], args[1])
                    print("Password updated successfully.")
                elif cmd == "pwcheck" and len(args) == 1:
                    r = sec.sys_assess_password(args[0])
                    print(f"Score: {r['score']}/100 ({r['rating'].upper()}) | Entropy: {r['entropy_bits']} bits")
                    for tip in r["feedback"]:
                        print(f"  * {tip}")
                elif cmd == "mkfile" and len(args) in {1, 2}:
                    perms = args[1] if len(args) == 2 else "rwxr-x---"
                    sec.sys_register_resource(session_id or "", args[0], permissions=perms)
                    print(f"Registered resource '{args[0]}' with permissions '{perms}'.")
                elif cmd == "chmod" and len(args) == 2:
                    sec.sys_chmod(session_id or "", args[0], args[1])
                    print(f"Updated permissions on '{args[0]}' to '{args[1]}'.")
                elif cmd == "lsres":
                    for r in sec.sys_list_resources(session_id or ""):
                        print(f"  {r['permissions']} ({r['octal']})  owner={r['owner']:<10}  {r['resource_path']}")
                elif cmd in {"sim-file", "sim-sys"} and len(args) == 2:
                    sec.sys_check_permission(session_id or "", args[0], args[1])
                    print(f"[ALLOWED] Action '{args[1]}' on '{args[0]}' succeeded.")
                elif cmd == "seclogs":
                    limit = int(args[0]) if args else 15
                    for row in sec.sys_get_security_logs(session_id or "", limit=limit):
                        ts = datetime.datetime.fromtimestamp(row["timestamp"]).strftime("%H:%M:%S")
                        ok = "OK" if row["success"] else "DENIED/FAIL"
                        print(
                            f"  [{ts}] {row['event_type']:<22} user={str(row['username']):<10} "
                            f"{ok:<11} {row['details']}"
                        )
                elif cmd == "sim-attack":
                    if not session_id:
                        print("Log in as a non-admin user (e.g. `login aya Aya@2026!`) first to test attack detection.")
                        continue
                    print("Simulating rapid unauthorized privilege-escalation scan...")
                    for res, act in [
                        ("/system/kernel.cfg", "write"),
                        ("/system/passwd", "delete"),
                        ("process", "kill"),
                        ("memory", "clear"),
                        ("disk0", "reset"),
                        ("/system/boot", "write"),
                    ]:
                        try:
                            sec.sys_check_permission(session_id, res, act)
                        except (PermissionDeniedError, AccountLockedError, AuthenticationError) as e:
                            print(f"  Blocked: {e}")
                    time.sleep(0.3)
                elif cmd == "ai-eval":
                    det = SecurityAnomalyDetector().fit_default()
                    m = det.evaluate_simulation()
                    print(f"AI Backend : {m['backend']}")
                    print(f"Tested     : {m['samples_tested']} windows (100 normal + 100 attacks)")
                    print(f"TP={m['tp']}  FP={m['fp']}  TN={m['tn']}  FN={m['fn']}")
                    print(
                        f"Accuracy={m['accuracy']*100:.1f}% | Precision={m['precision']*100:.1f}% | "
                        f"Recall={m['recall']*100:.1f}% | F1={m['f1_score']*100:.1f}%"
                    )
                else:
                    print("Unknown command or wrong arguments. Type 'help'.")
            except (PermissionDeniedError, AuthenticationError, SecurityError, ValueError) as err:
                print(f"[SECURITY ERROR] {err}")


if __name__ == "__main__":
    run_demo()
