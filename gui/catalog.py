"""Readable names for the terminal commands, grouped for the menu and for help.

A command that is not listed here still works. It appears under "Other".
"""
GROUPS = {
    "My account": {
        "whoami": "Current user", "passwd": "Change password", "logout": "Sign out",
    },
    "Users": {
        "users": "List users", "adduser": "Create user", "deluser": "Delete user",
        "chrole": "Change user role", "unlock": "Unlock user",
    },
    "Files": {
        "ls": "List folder", "mkdir": "Create folder", "touch": "Create file",
        "cat": "Read file", "write": "Write file", "append": "Add to file",
        "rename": "Rename", "cp": "Copy", "mv": "Move", "rm": "Delete", "stat": "File details",
    },
    "Permissions": {
        "lsres": "List permissions", "checkperm": "Check permission",
        "chmod": "Change permissions", "mkres": "Register resource",
    },
    "Security": {
        "seclogs": "Security logs", "pwcheck": "Test password strength",
        "aieval": "Test AI detector", "simattack": "Simulate attack",
    },
    "Devices (I/O)": {
        "iodevs": "List devices", "io": "Send I/O request", "iostat": "Request details",
        "iolog": "Request history", "iometrics": "I/O performance",
        "iosched": "Change I/O scheduler", "iofault": "Simulate device fault",
    },
    "Process synchronization": {
        "spawn": "Process sandbox", "run": "Run processes", "ps": "List processes",
        "kill": "Kill process", "semaphore": "Set semaphore",
    },
}
ABOUT = {
    "login": "Sign in to your account.",
    "whoami": "Shows which account you are using.",
    "passwd": "Choose a new password for your own account.",
    "logout": "Ends your session.",
    "users": "Shows every account and whether it is locked. For admins.",
    "adduser": "Makes a new account with its own home folder. For admins.",
    "deluser": "Removes an account and signs that person out. For admins.",
    "chrole": "Changes what an account is allowed to do. For admins.",
    "unlock": "Opens an account that was locked after wrong passwords or an AI alert. For admins.",
    "ls": "Shows what is inside a folder.",
    "mkdir": "Makes a new folder.",
    "touch": "Makes a new, empty file.",
    "cat": "Shows the text inside a file.",
    "write": "Replaces all the text in an existing file.",
    "append": "Adds text to the end of a file and keeps what is already there.",
    "rename": "Gives a file or folder a new name in the same place.",
    "cp": "Makes a copy in another place.",
    "mv": "Moves a file or folder to another place.",
    "rm": "Deletes a file or folder. This cannot be undone.",
    "stat": "Shows the size, type and last change of an item.",
    "lsres": "Shows who owns each file, folder or device, and who may use it.",
    "checkperm": "Tests whether you are allowed to do something, without doing it.",
    "chmod": "Changes who may read, write or open an item. For admins.",
    "mkres": "Puts an item under your ownership, so permissions apply to it.",
    "seclogs": "Shows recent sign-ins, refusals and AI alerts. For admins.",
    "pwcheck": "Tells you how strong a password is. It is not saved.",
    "aieval": "Measures how well the AI tells attacks from normal use, on 200 simulated cases.",
    "simattack": "Pretends to be an attacker, to show the AI monitor reacting. "
                 "Sign in as a normal user first. The account will be locked.",
    "iodevs": "Shows the simulated hardware and what it is doing.",
    "io": "Asks a device to read or write data, then waits for it to finish.",
    "iostat": "Shows everything about one device request.",
    "iolog": "Shows the latest device requests.",
    "iometrics": "Shows how fast device requests are handled.",
    "iosched": "Chooses how devices pick their next request. For admins.",
    "iofault": "Breaks a device on purpose, or repairs it. For admins.",
    "spawn": "Creates a process that does the instructions you write, such as: read a.txt; add 5; write a.txt",
    "run": "Lets the processes work together and shows what happened.",
    "ps": "Shows every process in the sandbox and what it is doing.",
    "kill": "Ends a process. The OS takes back its locks.",
    "semaphore": "Makes a semaphore, or changes its value. Processes wait while it is 0.",
}
# Safe lists that need no settings: their result appears as soon as they are opened.
OPEN_AT_ONCE = {"whoami", "iodevs", "iolog", "iometrics"}
OPEN_AT_ONCE_ADMIN = {"users", "seclogs"}
# Forms that ask before they run: (question, what will happen). {names} are the form's settings.
CONFIRM = {
    "rm": ("Delete {path}?", "If it is a folder, everything inside it is deleted too. This cannot be undone."),
    "write": ("Replace all the text in {path}?", "The text that is in the file now will be lost."),
    "deluser": ("Delete the user {username}?", "The account is removed and that person is signed out."),
    "simattack": ("Simulate an attack from your account?",
                  "A normal account will be locked until an admin unlocks it."),
}

TITLES = {"login": "Sign in"}
for _commands in GROUPS.values():
    TITLES.update(_commands)


def title(name):
    return TITLES.get(name, name.replace("_", " ").replace("-", " ").capitalize())


def about(name, function=None):
    """What a command does. Unlisted commands use the first line of their docstring."""
    return ABOUT.get(name) or (getattr(function, "__doc__", None) or "").strip().split("\n")[0].replace("`", "")


def grouped(names):
    """Return [(group, [command, ...]), ...] for the given commands, without empty groups."""
    names, result = list(names), []
    for group, commands in GROUPS.items():
        found = [name for name in commands if name in names]
        if found:
            result.append((group, found))
    other = [name for name in names if name not in TITLES]
    if other:
        result.append(("Other", other))
    return result
