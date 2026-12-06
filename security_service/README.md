# OS Security Service (Service #12 — Afifi)

Centralized kernel Security Service for the Python OS Simulation project.

## Features Implemented
- **User Authentication & Sessions:** `sys_login`, `sys_logout`, `sys_get_current_user`, inactivity session expiration, brute-force account lockout & automatic unlock.
- **Secure Password Storage:** Salted `bcrypt` password hashing (with automatic `hashlib.scrypt` fallback) + SQLite persistence + password strength scorer (`sys_assess_password`).
- **Role-Based Access Control (RBAC) & Resource Permissions:** `admin`, `user`, `guest` roles + Unix-style `rwxr-xr--` / octal `755` / shorthand `rwx` permissions (`sys_check_permission`, `sys_require_role`, `sys_register_resource`, `sys_chmod`, `sys_chown`).
- **Multithreading Support:** Thread-safe shared lock (defaults to `threading.RLock`, accepts Ahmed's custom lock via `lock=...`), background `SecurityMonitorThread`, and real-time `event_queue`.
- **AI Anomaly / Intrusion Detection (Bonus +3 marks):** Background `AISecurityMonitor` running Isolation Forest (`scikit-learn` when installed, or built-in pure-NumPy Isolation Forest) on live security logs to detect brute-force & privilege-escalation bursts and automatically lock/revoke suspicious sessions.

---

## Quick Start

```powershell
# Run automated tests (includes multithreading & AI anomaly tests)
python -m unittest security_service/test_security_service.py -v

# Launch interactive CLI demo
python -m security_service.demo_cli
```

Default admin credentials on fresh database: `admin` / `Admin@123`.

---

## Team Integration Snippets

```python
from security_service import SecurityService, PermissionDeniedError, AuthenticationError

security = SecurityService(db_path="os_security.db", enable_ai_monitor=True)
```

### Joe (CLI & GUI)
```python
# On login:
session = security.sys_login(username, password)
session_id = session["session_id"]

# Wrap OS service calls:
try:
    file_manager.delete_file(session_id, path)
except (PermissionDeniedError, AuthenticationError) as err:
    show_popup_or_print(str(err))
```

### Aya (File Management)
```python
# At the top of every file/folder operation:
security.sys_check_permission(session_id, path, "read")   # or create/write/rename/copy/move/delete

# Sync metadata on create / rename / delete:
security.sys_register_resource(session_id, path, permissions="rwxr-x---")
security.sys_rename_resource(old_path, new_path)
security.sys_remove_resource(path)
```

### Ahmed (Process Sync & AI)
```python
# Inject shared lock:
security = SecurityService(lock=ahmed_kernel_lock)

# Consume live security event stream & flag anomalies:
event = security.get_event_queue().get()
security.sys_flag_suspicious_session(session_id, reason="Anomalous login burst")
```

### Layan (CPU/IPC), Habiba (Memory), Youmna (I/O)
```python
# Layan (CPU/IPC):
security.sys_check_permission(session_id, "process", "kill")

# Habiba (Memory):
security.sys_require_role(session_id, "admin")

# Youmna (I/O):
security.sys_check_permission(session_id, device_name, "access")  # or "reset" / "mount"
```
