# File Management (Aya)

Everything is in one file, `file_management.py`. It sits in the main folder of the
repository, next to `security.py`. Nothing extra needs to be installed for this part.

## Run it with the whole team OS

From the main folder of the repository:

```bash
pip3 install bcrypt numpy
python3 -m gui gui --services security --services file_management
```

Use `cli` in place of `gui` for the terminal. The first line installs what Afifi's
security part needs. Sign in as `admin` with the password `Admin@123`.

## The file commands

| Command | What it does | Example |
|---|---|---|
| `ls` | List a folder | `ls /home/aya` |
| `mkdir` | Create a folder | `mkdir /home/aya/docs` |
| `touch` | Create an empty file | `touch /home/aya/notes.txt` |
| `cat` | Show the text of a file | `cat /home/aya/notes.txt` |
| `write` | Replace the text of a file | `write /home/aya/notes.txt "Hello"` |
| `append` | Add text to the end | `append /home/aya/notes.txt " again"` |
| `rename` | Rename a file or folder | `rename /home/aya/notes.txt plan.txt` |
| `cp` | Copy a file or folder | `cp /home/aya/plan.txt /shared/plan.txt` |
| `mv` | Move a file or folder | `mv /shared/plan.txt /tmp/plan.txt` |
| `rm` | Delete a file or folder | `rm /tmp/plan.txt` |
| `stat` | Show the details of an item | `stat /home/aya/plan.txt` |

Put text with spaces between quotes. In the GUI, the same commands are in
**System services**.

## Where users can create files

These rules come from Afifi's security part:

| Folder | Who can create files there |
|---|---|
| `/home/aya` | Only the user `aya` (and the admin) |
| `/shared` and `/tmp` | Every user |
| `/` and `/system` | Only the admin |

- The admin creates users with `adduser`. Each user gets a home folder, such as `/home/aya`.
- Files in a home folder are private. Other users cannot read or change them.
- Files in `/shared` can be read by other users, but only the owner can change them.

The simulated disk is the `os_storage/disk` folder. Do not add `os_storage` or
`os_security.db` to GitHub, because they are created again on every computer.

## For Joe (GUI)

The `--services file_management` option already adds every command above.
Nothing needs to change in the GUI.

If you want your own screen for files, use `start()`, which does not freeze the window:

```python
from file_management import FileManager
import security

files = FileManager("os_storage", security)

def check_task(task):
    if not task.is_done():
        window.after(50, check_task, task)
    elif task.error is not None:
        messagebox.showerror("File error", task.error_message)
    else:
        print("Finished:", task.result)

task = files.start(session_id, "copy", "/shared/a.txt", "/shared/b.txt")
check_task(task)
```

The actions are `create_file`, `create_folder`, `read`, `write`, `append`, `rename`,
`copy`, `move`, `delete`, `list` and `info`.

## For Afifi (Security)

File Management calls your four functions:

| Function | When |
|---|---|
| `sys_check_permission(session_id, path, action)` | At the start of every operation |
| `sys_register_resource(session_id, path)` | After a create or a copy |
| `sys_rename_resource(old_path, new_path)` | After a rename or a move |
| `sys_remove_resource(path)` | After a delete |

- An error from `sys_check_permission` means "no". Its message is shown to the user.
- Copy and move also check `create` on the new path.
- For a folder, every item inside it is checked and updated too.
- Inside `/home/...`, new items are registered with `permissions="rwx------"`.

**Problem found during testing:** your AI monitor locks the account after about 8
security events in 10 seconds, even when they all succeed. Copying a folder with 3 files
creates more than 8, so the admin was locked out during normal use. Could the AI count
only failed or denied events, or ignore `PERMISSION_GRANTED` and `RESOURCE_REGISTERED`?

## For Ahmed (Process synchronization, AI)

File Management protects its own files with locks (PART 2 of the file).
Your code does not need to lock files again.

If the AI part needs data about file use:

```python
files.add_listener(record_file_task)  # record_file_task(task) is called after every action
```

## For Aya: present this part

```bash
python3 file_management.py
```

This demo works alone, without the other parts. The file has 8 parts, with a title
above each one:

| Part | What it does |
|---|---|
| 1. Errors | The error types |
| 2. Locks | Stops two threads from changing the same file together |
| 3. File operations | Create, read, write, rename, copy, move, delete |
| 4. Worker threads | The multithreading |
| 5. FileManager | The class that the other parts use |
| 6. Temporary security | Only used when Afifi's part is not loaded |
| 7. Commands | The commands that appear in Joe's GUI and terminal |
| 8. Demo | Shows everything in the terminal |

**Where is the multithreading?**
In PART 4. Every action goes into a queue. One of 4 worker threads takes it and does the work.

**How are race conditions prevented?**
In PART 2. An operation locks its path first. Another thread that needs the same path
must wait. Operations on different files still run at the same time.

**How is deadlock prevented?**
In the bank accounts lab, each thread held one lock and waited for the other.
Here, a thread waits until all the paths it needs are free, then takes them together.
A waiting thread holds nothing. This removes the "hold and wait" condition of deadlock.

**Where are read() and write()?**
In PART 3, with `os.open`, `os.read`, `os.write` and `os.close`. They use file
descriptors like the C lab. Reading stops when `os.read` returns nothing (EOF).
Writing repeats, because `os.write` may write only a part of the data.
