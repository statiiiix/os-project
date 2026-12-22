# Process Synchronization (service #1)

An open sandbox: write what processes do, run them together on real files, and try to break them. Python 3.10+, standard library only.

```bash
python3 -m gui gui --services team_services           # window
python3 -m gui cli --services team_services           # terminal
```

Nothing is scripted. Every process is a real thread. The CPU goes to one process at a time, for one instruction, so another process can come in between any two instructions. The sandbox only reports what really happened.

## Instructions

| Instruction | What it does |
|---|---|
| `read a.txt` | Copy the file into the process's own memory |
| `add 5` | Add a number or a text to the memory. `add b.txt` adds the number in that file |
| `set 7` | Put a value in the memory |
| `write a.txt` | Save the memory in the file |
| `check a.txt` | Report a problem if the file changed after it was read |
| `put q` / `take q` | Add the memory to a list in a file, or take the first value out |
| `lock a.txt` / `unlock a.txt` | Mutex for one file |
| `wait s` / `signal s` | Semaphore |
| `work` | Be busy for one turn |

## Ways to break it

| Try this | What happens |
|---|---|
| Two processes: `read a.txt`, `add 5`, `write a.txt` | Race condition: the file says 5, not 10 |
| The same, but only one of them uses `lock` | Still lost: a lock only works if every process uses it |
| One locks `a.txt` then `b.txt`, the other `b.txt` then `a.txt` | Deadlock. Kill one, or turn on **OS breaks deadlocks** |
| **Stop** a process while it has a lock | Everybody else waits, until you continue or kill it |
| **Kill** a process between `read` and `write` | Its work is gone, and the OS takes back its locks |
| Never `unlock`, or `unlock` something that is not yours | The OS reports it, or the process crashes |
| Start a Producer and a Consumer, then raise `items` by hand | The consumer takes from an empty queue |
| Change or delete a file while processes run | They notice, or crash |
| **Step this one** | You are the scheduler: choose exactly who goes next |

Files are on the Team OS disk, in `/home/<user>/my-files`, and go through the file service, so security checks every access. Nothing outside the Team OS disk is touched. You can also change them with `write` in the terminal.

Why the file service does not prevent the race: it protects one read or one write. Adding needs both, and another process can come in between.

## Terminal

The commands use the same sandbox as the app.

| Command | Example |
|---|---|
| `spawn` | `spawn "read a.txt; add 5; write a.txt" 3` (0 times means forever) |
| `run` | `run 50` does at most 50 instructions and prints them |
| `ps`, `kill` | `kill 2` |
| `semaphore` | `semaphore items 0` |

Code: `sandbox.py` (engine), `../sync.py` (commands), `../sync_panel.py` (screen).

## Standalone

```bash
python3 -m process_sync all          # every demo
python3 -m process_sync demo         # guided walkthrough
python3 -m unittest discover -s tests -v
```

Design notes: `docs/Part1_Process_Synchronization.md`. Console commands: `sync.py`. Desktop app: `sync_panel.py`.
