"""Team OS integration for Process Synchronization (service #1).

Adds the "Process Sync" app to the desktop: a sandbox where the user writes what
processes do, runs them together on real files, and tries to break them. The
terminal commands use the same sandbox as the app.

    spawn <program> [repeat]     spawn "read a.txt; add 5; write a.txt" 3
    run [steps]                  let the processes work, and print what happened
    ps                           list the processes
    kill <process>               end a process
    semaphore <name> <value>     make or change a semaphore

The files are on the Team OS disk, in the home folder of the signed-in user. That
goes through the team's file service, so it checks permissions. Without that
service, the files are kept in memory.

Run from the repository root:
    python3 -m gui gui --services team_services
    python3 -m gui cli --services team_services
"""
from __future__ import annotations

import sys

from process_sync.sandbox import MemoryDisk, Sandbox

FOLDER = "my-files"
_security = None          # set by register(); the console's security backend
_console = None           # set by register()
_sandbox = None           # the sandbox of the session that is signed in now
_owner = None             # that session


class TeamDisk:
    """A folder on the Team OS disk, used through the team's file service."""

    def __init__(self, files, session_id: str, folder: str):
        self.files, self.session_id, self.place = files, session_id, folder
        self._known: set[str] = set()              # files that certainly exist
        self._make("create_folder", folder)

    def _make(self, action: str, path: str) -> None:
        from file_management import AccessDeniedError, FileManagementError
        try:
            self.files.run(self.session_id, "info", path)
        except AccessDeniedError:
            raise
        except FileManagementError:                 # it does not exist yet
            self.files.run(self.session_id, action, path)

    def read(self, name: str) -> str:
        return self.files.run(self.session_id, "read", f"{self.place}/{name}")

    def write(self, name: str, text: str) -> None:
        path = f"{self.place}/{name}"
        if path not in self._known:
            self._make("create_file", path)
            self._known.add(path)
        self.files.run(self.session_id, "write", path, text)

    def names(self) -> list[str]:
        """The files in this folder."""
        return [item["name"] for item in self.files.run(self.session_id, "list", self.place)
                if not item["is_folder"]]

    def delete(self, name: str) -> None:
        self.files.run(self.session_id, "delete", f"{self.place}/{name}")
        self._known.discard(f"{self.place}/{name}")


def open_disk(session_id: str | None, folder: str):
    """The user's folder on the Team OS disk, or memory if that cannot be used."""
    service = sys.modules.get("file_management")
    files = getattr(service, "console_files", None)
    # Guests may not create files. The --demo sign-in has no file permissions.
    if (session_id is None or files is None or _console.role == "guest"
            or files.service.security is not _security):
        return MemoryDisk()
    return TeamDisk(files, session_id, f"/home/{_console.username}/{folder}")


def _require_session(session_id: str) -> None:
    """Raise the security backend's own error if the session is not valid."""
    if _security is not None:
        _security.sys_get_current_user(session_id=session_id)


def get_sandbox(session_id: str | None) -> Sandbox:
    """The sandbox of this session. Another session starts with a new one."""
    global _sandbox, _owner
    if _sandbox is None or _sandbox.closed or _owner != session_id:
        if _sandbox is not None:
            _sandbox.close()
        # With the team's scheduler, the processes are real apps. Without it, the sandbox has its own CPU.
        real = getattr(sys.modules.get("process_sync_ai"), "sandbox_cpu", lambda: None)
        _sandbox, _owner = Sandbox(open_disk(session_id, FOLDER), real()), session_id
    return _sandbox


def sys_spawn(session_id: str, program: str, repeat: int = 1) -> str:
    """Create a process that does the given instructions."""
    _require_session(session_id)
    process = get_sandbox(session_id).create(program, repeat)
    return f"Created {process.name}. Type run to let the processes work."


def sys_run(session_id: str, steps: int = 100) -> str:
    """Let the processes work, one instruction at a time, and tell what happened."""
    _require_session(session_id)
    if not 1 <= steps <= 1000:
        raise ValueError("steps must be between 1 and 1000.")
    sandbox = get_sandbox(session_id)
    before, done = sandbox.count, 0
    while done < steps and sandbox.step():
        done += 1
    text, kind = sandbox.verdict()
    marks = {"bad": "!", "wait": "~", "good": "+"}
    lines = [f"{marks.get(e.kind, ' ')} {e.number:>3}  {e.who} {e.text}"
             for e in list(sandbox.events) if e.number > before]
    return "\n".join(lines + ["", ("RESULT: PROBLEM. " if kind == "bad" else "RESULT: OK. ") + text])


def sys_ps(session_id: str) -> list[dict]:
    """List the processes in the sandbox."""
    _require_session(session_id)
    sandbox = get_sandbox(session_id)
    return [{"process": p.pid, "state": p.shown_state, "next_instruction": p.next, "memory": p.memory,
             "waits_for": p.waits_for.partition(" ")[2], "has_locked": ", ".join(sandbox.holds(p))} for p in sandbox.processes]


def sys_kill(session_id: str, process: int) -> str:
    """End a process. The OS takes back its locks."""
    _require_session(session_id)
    get_sandbox(session_id).kill(process)
    return f"P{process} has ended."


def sys_semaphore(session_id: str, name: str, value: int) -> str:
    """Make a semaphore, or change its value."""
    _require_session(session_id)
    get_sandbox(session_id).set_semaphore(name, value)
    return f"Semaphore {name} is {value}."


def open_panel(parent):
    """Build the desktop app (imported here so the terminal works without Qt)."""
    from sync_panel import SyncPanel
    return SyncPanel(parent, get_sandbox(_console.session_id), sys.modules.get("process_sync_ai"), _console)


def register(console) -> None:
    """Add the commands and the desktop app to the team console."""
    global _security, _console
    _security, _console = console.security, console
    console.register("spawn", sys_spawn)
    console.register("run", sys_run)
    # With the team's scheduler, these two names belong to the real apps. The sandbox window
    # has its own list of processes and its own buttons to end them.
    for name, function in (("ps", sys_ps), ("kill", sys_kill)):
        if name not in console.commands:
            console.register(name, function)
    console.register("semaphore", sys_semaphore)
    console.register_app("Process Sync", "sync", "#573da0", open_panel, commands=("spawn", "run", "semaphore"))
