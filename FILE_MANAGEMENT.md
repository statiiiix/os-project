# File Management (Aya)

Everything is in `file_management.py`, next to `security.py`.

```bash
pip3 install bcrypt numpy scikit-learn
python3 -m gui gui --services security --services cpu_scheduling_ipc --services file_management
```

Demo without the other parts: `python3 file_management.py`

## Commands

`openfolder`, `ls`, `mkdir`, `touch`, `cat`, `write`, `append`, `rename`, `cp`, `mv`, `rm`, `stat`, `filefight`

- A name without `/` means an item in the open folder. At the start, that is the home folder.
- `write` and `append` make the file if it does not exist.
- Home folders are private. Files in `/shared` can be read by other users.

**Limits:** 5 MB for each file, 200 characters for each path. Each home folder may hold 20 MB and
500 items. `/shared`, `/tmp` and `/system` have the same limit each.

## File steps for apps

`file:read:<path>`, `file:write:<path>:<text>`, `file:append:<path>:<text>`, `file:delete:<path>`

`~/note.txt` means the home folder of the user. The text cannot contain a comma.

## For Joe

- Some buttons in **My files** give only part of the settings, for example Rename gives only `path`.
  Please open the form and ask for the rest.
- Please ask the `confirm` question for buttons in a panel too, because Delete is one of them.
- If you use `gui/catalog.py`, add `openfolder`, `filefight` and the field `folder`.

## For Aya: questions in the oral discussion

**What happens when an app writes a file?** (PART 2)
1. `handle_step` checks the permission with the session of the app.
2. File free: a worker thread writes it. File busy: the app stands in line.
3. The app gives the file back, and the next app in line is woken.

**Why does `handle_step` answer "wait" even when the file is free?**
One scheduler thread runs the steps of all apps. Slow disk work there would stop every app.

**How is the readers-writers problem solved?**
Many readers may use a file together. A writer needs it alone. There is one line, first come, first
served. A new reader cannot pass a waiting writer, so there is no starvation.

**Can apps deadlock on files?**
No. An app holds nothing while it waits, so there is no "hold and wait".
It also gives up after 30 seconds.

**Is there busy waiting?**
No. A waiting app sleeps in the scheduler, and the timers sleep too.

**Why does a step take 0.3 seconds?**
A real disk needs time. Without it, the waiting is too fast to see.

**What if an app is stopped while it writes?**
`app_ended` gives the file back and wakes the next app. The file is not damaged, because the new text
is written in a temporary file first and then swapped in.

**Why is one lock for the disk enough?** (PART 1)
Each change is short, because files are at most 5 MB. Readers do not need the lock at all.

**Is another part called while a lock is held?**
No. Security and the scheduler are only called when no lock is held.

**Why refuse a person, but let an app wait?**
A person should get an answer at once, and not look at a frozen window.

**What about `/home/aya/../../etc`?**
The path is cleaned first and becomes `/etc`. Then the permission for `/etc` is refused.
