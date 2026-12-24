"""Plain names and explanations for every setting and result in the system.

FIELDS: name used in the code -> (name on screen, explanation shown on hover).
A name that is not listed still works: it is shown as it is, without help.
"""
import re

FIELDS = {
    # Accounts
    "username": ("Username", "The name the person signs in with."),
    "user": ("User", "The account that did this."),
    "password": ("Password", "The secret word for the account. It is hidden while you type."),
    "old_password": ("Current password", "The password you use now, to prove it is really you."),
    "new_password": ("New password", "Use at least 8 characters with capitals, numbers and symbols."),
    "role": ("Role", "What the account may do. An admin manages the system, a user has normal access, "
             "and a guest can do very little."),
    "new_role": ("New role", "Admin manages the system, user has normal access, guest can do very little."),
    "status": ("Status", "The current condition, such as active or locked for an account, "
               "or completed or failed for a request."),
    "failed_attempts": ("Wrong passwords", "How many times in a row a wrong password was entered. "
                        "Too many will lock the account."),
    "last_login": ("Last sign-in", "When this account last signed in."),
    "login_time": ("Signed in at", "When you signed in."),
    "last_activity": ("Last activity", "When you last did something. A long pause ends the session."),
    "session_id": ("Session ID", "A secret code the system gives you at sign-in, so it knows each request "
                   "comes from you. Only the start is shown."),
    # Files and permissions
    "path": ("Path", "Where the file or folder is, starting with /. Example: /home/admin/notes.txt"),
    "new_path": ("New path", "Where it should go, including the new name. Example: /shared/notes.txt"),
    "folder": ("Folder", "The folder to open. Commands with only a name then work inside it."),
    "new_name": ("New name", "Only the name, without folders. Example: plan.txt"),
    "text": ("Text", "The words to put in the file."),
    "owner": ("Owner", "The user this item belongs to. The owner normally has the most rights."),
    "type": ("Type", "Whether this is a file, a folder (dir) or a device."),
    "permissions": ("Permissions", "Who may do what. Three groups of three letters: the owner, the owner's group "
                    "and everyone else. r = read, w = write, x = open or run, - = not allowed. "
                    "You can also type numbers, such as 755."),
    "octal": ("As numbers", "The same permissions as three digits, one each for owner, group and everyone. "
              "Add up 4 = read, 2 = write, 1 = open or run. So 7 means everything."),
    "action": ("Action", "What you want to do with the item."),
    # Security
    "limit": ("How many", "The largest number of entries to show, newest first."),
    "time": ("Time", "When it happened."),
    "event": ("Event", "What kind of thing happened."),
    "ok": ("Allowed", "Yes if it succeeded, no if it was refused or failed."),
    "details": ("Details", "More about what happened."),
    "resource": ("Item", "The file, folder or device it was about."),
    "risk_score": ("Risk", "How suspicious the AI monitor found this, from 0 (normal) to 1 (very suspicious)."),
    "score": ("Score", "Password strength from 0 (very weak) to 100 (very strong)."),
    "rating": ("Rating", "The score in words."),
    "entropy_bits": ("Guessing difficulty", "Entropy in bits. Each extra bit makes the password twice as hard "
                     "to guess. Above 60 is good."),
    "feedback": ("How to improve", "What would make this password stronger."),
    "note": ("Note", "Something to know about this result."),
    "probes_blocked": ("Attacks blocked", "How many forbidden actions the system refused during the simulation."),
    "ai_alerts_triggered": ("AI alerts", "How many times the AI monitor reported this account as suspicious."),
    "latest_alert": ("Latest alert", "Why the AI monitor raised its last alert."),
    "next_step": ("Next step", "What to do now."),
    "backend": ("AI method", "The program library that runs the detector."),
    "samples_tested": ("Cases tested", "How many simulated cases were checked: some normal, some attacks."),
    "tp": ("Attacks caught", "True positives: attacks that the AI correctly reported."),
    "fp": ("False alarms", "False positives: normal behaviour wrongly reported as an attack."),
    "tn": ("Normal, left alone", "True negatives: normal behaviour that was correctly not reported."),
    "fn": ("Attacks missed", "False negatives: attacks that the AI did not notice."),
    "accuracy": ("Accuracy", "The share of all cases it judged correctly. 1.0 means every one."),
    "precision": ("Precision", "When it raises an alarm, how often it is right. 1.0 means always."),
    "recall": ("Recall", "Out of all real attacks, the share it caught. 1.0 means all of them."),
    "f1_score": ("F1 score", "Precision and recall combined in one number. 1.0 is perfect."),
    # Devices
    "device": ("Device", "The simulated hardware to use: a disk, the network, a printer or a console."),
    "device_id": ("Device", "The name of the simulated hardware."),
    "device_type": ("Kind", "What sort of hardware it is."),
    "state": ("State", "Idle means it has nothing to do, busy means it is working, "
              "error means it is broken and refuses requests."),
    "queue_len": ("Waiting", "How many requests are in line for this device."),
    "active_request_id": ("Working on", "The number of the request it is handling right now."),
    "completed_count": ("Completed", "How many requests finished successfully."),
    "failed_count": ("Failed", "How many requests could not be done."),
    "utilization_pct": ("Busy %", "The share of time since the start that the device was working."),
    "operation": ("Operation", "Read gets data from the device. Write sends data to it."),
    "op_type": ("Operation", "Read gets data from the device. Write sends data to it."),
    "size_kb": ("Size (KB)", "How much data to move. 1024 KB is 1 MB. Bigger requests take longer."),
    "priority": ("Priority", "How urgent it is, from 1 (most urgent) to 10 (can wait)."),
    "block": ("Block number", "The position on the disk. Nearby positions are faster to reach. "
              "Leave -1 if it does not matter."),
    "block_id": ("Block number", "The position on the disk that was used."),
    "request_id": ("Request no.", "Every request gets its own number. You can find it in Request history."),
    "pid": ("Process ID", "The number of the process that asked for this."),
    "is_prefetch": ("Read ahead", "Yes if the AI loaded this early, because it guessed you would need it next."),
    "wait_time_ms": ("Waited (ms)", "Time spent in line before the device started. 1000 ms is one second."),
    "service_time_ms": ("Worked (ms)", "Time the device spent doing the request."),
    "turnaround_time_ms": ("Total (ms)", "Waiting and working time together."),
    "error_msg": ("Problem", "Why the request failed."),
    "scheduler_mode": ("Scheduler", "How the next request is chosen. FCFS is first come, first served. "
                       "AI picks the order it expects to be fastest."),
    "mode": ("Scheduler", "FCFS is first come, first served. SSTF takes the nearest position on the disk. "
             "AI picks the order it expects to be fastest."),
    "policy": ("Scheduler", "How this device chooses its next request: FCFS, SSTF or AI."),
    "max_queue_size": ("Room in line", "The most requests that can wait. More are refused."),
    "wait_ms": ("Waited (ms)", "Time spent in line before the device started. 1000 ms is one second."),
    "turnaround_ms": ("Total (ms)", "Waiting and working time together."),
    "faulty": ("Device is broken", "Tick to break the device. Untick and run again to repair it."),
    "foreground_completed_count": ("Asked for", "Completed requests that a user or process asked for."),
    "prefetch_completed_count": ("Read ahead", "Completed requests that the AI started early by itself."),
    "avg_wait_ms": ("Average wait (ms)", "How long a request usually stays in line."),
    "avg_service_ms": ("Average work (ms)", "How long a device usually works on a request."),
    "avg_turnaround_ms": ("Average total (ms)", "Waiting and working time together, on average."),
    "throughput_req_per_sec": ("Requests per second", "How much work gets done each second. Higher is better."),
    # Process synchronization
    "program": ("Program", "What the process does, with ; between the instructions. "
                "Example: lock a.txt; read a.txt; add 5; write a.txt; unlock a.txt. "
                "You can use read, add, set, write, check, put, take, lock, unlock, wait, signal and work."),
    "repeat": ("Repeat", "How many times the process does its whole program. 0 means forever."),
    "steps": ("Steps", "The most instructions to do. It stops earlier if no process can continue."),
    "process": ("Process", "The number of the process. P2 is number 2."),
    "name": ("Name", "The name of the semaphore."),
    "value": ("Value", "How many processes may still pass. At 0, the next one must wait."),
    "next_instruction": ("Next instruction", "What the process does when it gets the CPU again."),
    "memory": ("Memory", "What the process read or calculated, and has not saved yet."),
    "waits_for": ("Waits for", "The lock or semaphore that this process needs before it can continue."),
    "has_locked": ("Has locked", "The files that only this process may use now."),
}

# Settings with a fixed set of answers are shown as a list to pick from.
CHOICES = {
    "role": ["user", "admin", "guest"],
    "new_role": ["user", "admin", "guest"],
    "action": ["read", "write", "execute", "create", "delete"],
    "device": ["disk0", "net0", "printer0", "console0"],
    "operation": ["read", "write"],
    "mode": ["AI", "SSTF", "FCFS"],
}

# Values written in capitals in the code, such as IDLE or LOGIN_SUCCESS.
CODED = {"state", "status", "device_type", "op_type", "event"}


def field_label(name):
    if name in FIELDS:
        return FIELDS[name][0]
    return re.sub(r"(?<=[a-z])(?=[A-Z])", " ", str(name)).replace("_", " ").capitalize()


def field_help(name):
    return FIELDS[name][1] if name in FIELDS else ""


def cell(key, value):
    """One value as readable text."""
    if value is None or value == "":
        return "-"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, dict):
        return ", ".join(f"{field_label(k)}: {cell(k, v)}" for k, v in value.items())
    if isinstance(value, (list, tuple)):
        return "\n".join(cell(key, item) for item in value) or "-"
    if key in CODED and isinstance(value, str) and value.isupper():
        return value.replace("_", " ").capitalize()
    return str(value)


def table(records):
    """Column names and rows for a list of records. Columns that are always empty are left out."""
    keys = list(dict.fromkeys(key for record in records for key in record))
    keys = [key for key in keys if any(record.get(key) not in (None, "") for record in records)]
    return keys, [[cell(key, record.get(key)).replace("\n", ", ") for key in keys] for record in records]
