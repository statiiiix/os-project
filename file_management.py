"""File Management part of the team OS (Aya).

Team OS: python3 -m gui gui --services security --services cpu_scheduling_ipc --services file_management
Alone:   python3 file_management.py
PART 1: File operations and limits.  PART 2: Files in use by apps.  PART 3: Buttons and panels.  PART 4: Demo.
"""
import atexit
import concurrent.futures
import os
import posixpath
import shutil
import tempfile
import threading
import time
import uuid

STORAGE_FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "os_storage")
MB = 1024 * 1024
MAX_FILE_SIZE = 5 * MB
DISK_QUOTA = 20 * MB          # for each home folder, and for /shared, /tmp and /system
MAX_ITEMS = 500               # files and folders, counted in the same way
MAX_PATH_LENGTH = 200
MAX_SHOWN = 20000             # characters that are sent to the window
COMMAND_TIMEOUT = 60          # seconds
APP_WAIT_TIMEOUT = 30         # an app gives up after waiting this long for a file
APP_STEP_SECONDS = 0.3        # an app keeps its file this long, like on a real disk
MAIN_FOLDERS = ["/", "/home", "/shared", "/system", "/tmp"]
IGNORED_NAMES = [".DS_Store", "Thumbs.db"]
# What the security part is asked for each action
PERMISSIONS = {"create_file": "create", "create_folder": "create", "append": "write", "info": "stat"}
CHANGES = ["write", "append", "rename", "move", "delete"]


class FileManagementError(Exception):
    """The message can be shown to the user."""


class AccessDeniedError(FileManagementError):
    """The security part said no."""


# ======================================================================
# PART 1: File operations and limits
#
# "/home/aya/a.txt" is a path on the simulated disk, which is a normal folder.
# One lock protects the disk, and each change holds it only for a moment. Readers need
# no lock: a new text is written in a temporary file and swapped in, so a reader always
# gets the complete old text or the complete new text.
# Security is never called while the lock is held.
# ======================================================================
class FileManager:
    def __init__(self, storage_folder, security):
        self.security = security
        self.service = self       # Ahmed's part uses files.service.security
        self.disk_folder = os.path.join(os.path.realpath(storage_folder), "disk")
        self.temp_folder = os.path.join(os.path.realpath(storage_folder), "temp")
        shutil.rmtree(self.temp_folder, ignore_errors=True)
        os.makedirs(self.temp_folder)
        for folder in MAIN_FOLDERS:
            os.makedirs(self.real_path(folder), exist_ok=True)
        self.disk_lock = threading.Lock()
        self.app_files = None     # PART 2 sets this
        self.workers = concurrent.futures.ThreadPoolExecutor(4, "File worker")

    def run(self, session_id, action, path, value=None):
        """Do an action on a worker thread and return its result.
        value: the text (write, append), the new name (rename) or the new path (copy, move)."""
        job = self.workers.submit(self.do_action, session_id, action, path, value)
        try:
            return job.result(COMMAND_TIMEOUT)
        except concurrent.futures.TimeoutError:
            raise FileManagementError("This takes very long. It continues in the background.")

    def do_action(self, session_id, action, path, value=None, is_app=False):
        """Every action passes here: clean the path, check the permission, check files in use."""
        if not hasattr(self, "sys_" + action):
            raise FileManagementError("Unknown file action: " + str(action))
        try:
            path = self.clean_path(path)
            self.check_permission(session_id, path, self.get_permission(action, path))
            if action in ["rename", "move", "delete"] and (path in MAIN_FOLDERS or posixpath.dirname(path) == "/home"):
                raise FileManagementError("Main folders and home folders cannot be renamed, moved or deleted.")
            if self.app_files is not None and not is_app and action in CHANGES:
                self.app_files.refuse_if_used(path)
            if self.get_permission(action, path) == "create" and action in CHANGES:
                self.sys_create_file(session_id, path)      # write also makes a new file
            function = getattr(self, "sys_" + action)       # "read" calls sys_read
            if value is None:
                return function(session_id, path)
            return function(session_id, path, value)
        except OSError as error:
            raise FileManagementError("The computer reported a problem: " + str(error.strerror))

    def get_permission(self, action, path):
        if action in ["write", "append"] and not os.path.exists(self.real_path(path)):
            return "create"
        return PERMISSIONS.get(action, action)

    def sys_create_file(self, session_id, path):
        return self.add_items(session_id, [[path, None, False]])

    def sys_create_folder(self, session_id, path):
        return self.add_items(session_id, [[path, None, True]])

    def sys_copy(self, session_id, path, new_path):
        new_path = self.clean_path(new_path)
        self.check_permission(session_id, new_path, "create")
        self.check_exists(path)
        if is_inside(new_path, path):
            raise FileManagementError("An item cannot be copied into itself.")
        new_items = []
        for old in [path] + self.list_inside(path):
            self.check_permission(session_id, old, "copy")
            source = self.real_path(old)
            new_items.append([new_path + old[len(path):], source, os.path.isdir(source)])
        return self.add_items(session_id, new_items)

    def add_items(self, session_id, new_items):
        """Create or copy. Each item: [path, real source or None, is folder]. The first one is the top."""
        top = new_items[0][0]
        self.check_new_place(top)
        # The owner is saved first, so a new file never exists without an owner.
        for path, source, is_folder in new_items:
            check_length(path)
            if path.startswith("/home/"):
                self.security.sys_register_resource(session_id, path, permissions="rwx------")
            else:
                self.security.sys_register_resource(session_id, path)
        temp = self.new_temp_path()
        try:
            with self.disk_lock:
                self.check_new_place(top)
                total = 0
                for path, source, is_folder in new_items:
                    if source is not None and not is_folder:
                        check_size(os.path.getsize(source))
                        total = total + os.path.getsize(source)
                self.check_space(top, total, len(new_items))
                # Everything is built in the temp folder, and then appears in one step.
                for path, source, is_folder in new_items:
                    target = temp + path[len(top):]
                    if is_folder:
                        os.mkdir(target)
                    elif source is None:
                        open(target, "x").close()
                    else:
                        shutil.copyfile(source, target)
                os.rename(temp, self.real_path(top))
        except Exception:
            remove_from_disk(temp)
            if not os.path.exists(self.real_path(top)):
                for path, source, is_folder in new_items:
                    self.security.sys_remove_resource(path)
            raise
        return top

    def sys_read(self, session_id, path):
        self.check_is_file(path)
        with open(self.real_path(path), "rb") as file:
            data = file.read(MAX_FILE_SIZE + 1)
        check_size(len(data))
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            raise FileManagementError("This is not a text file, so it cannot be opened here.")

    def sys_write(self, session_id, path, text):
        return self.save_text(path, text, False)

    def sys_append(self, session_id, path, text):
        return self.save_text(path, text, True)

    def save_text(self, path, text, keep_old_text):
        temp = self.new_temp_path()
        with self.disk_lock:
            self.check_is_file(path)
            with open(self.real_path(path), "rb") as file:
                old_data = file.read()
            data = text.encode("utf-8", "replace")
            if keep_old_text:
                data = old_data + data
            check_size(len(data))
            self.check_space(path, len(data) - len(old_data), 0)
            try:
                with open(temp, "wb") as file:
                    file.write(data)
                os.replace(temp, self.real_path(path))
            finally:
                remove_from_disk(temp)
        return path

    def sys_rename(self, session_id, path, new_name):
        if "/" in new_name or "\\" in new_name:
            raise FileManagementError("A name cannot contain / or \\.")
        return self.change_path(path, self.clean_path(posixpath.join(posixpath.dirname(path), new_name)))

    def sys_move(self, session_id, path, new_path):
        new_path = self.clean_path(new_path)
        self.check_permission(session_id, new_path, "create")
        return self.change_path(path, new_path)

    def change_path(self, path, new_path):
        if is_inside(new_path, path):
            raise FileManagementError("The item is already there, or it would go inside itself.")
        with self.disk_lock:
            self.check_exists(path)
            self.check_new_place(new_path)
            old_paths = [path] + self.list_inside(path)
            for old in old_paths:
                check_length(new_path + old[len(path):])
            if get_area(path) != get_area(new_path):
                self.check_space(new_path, self.get_size(old_paths), len(old_paths))
            os.rename(self.real_path(path), self.real_path(new_path))
        for old in old_paths:
            self.security.sys_rename_resource(old, new_path + old[len(path):])
        return new_path

    def sys_delete(self, session_id, path):
        self.check_exists(path)
        old_paths = [path] + self.list_inside(path)
        for old in old_paths:
            self.check_permission(session_id, old, "delete")
        temp = self.new_temp_path()
        with self.disk_lock:
            self.check_exists(path)
            if [path] + self.list_inside(path) != old_paths:
                raise FileManagementError("This folder has just changed. Please try again.")
            os.rename(self.real_path(path), temp)
        remove_from_disk(temp)
        for old in old_paths:
            self.security.sys_remove_resource(old)
        return path

    def sys_list(self, session_id, path):
        """Return a list of dictionaries. Folders come first."""
        if posixpath.dirname(path) == "/home" and not os.path.exists(self.real_path(path)):
            return []             # a home folder that was not used yet
        if not os.path.isdir(self.real_path(path)):
            raise FileManagementError("The folder " + path + " does not exist.")
        folders = []
        files = []
        for name in sorted(os.listdir(self.real_path(path)), key=str.casefold):
            real_item = os.path.join(self.real_path(path), name)
            if name in IGNORED_NAMES or not os.path.exists(real_item):
                continue
            item = self.sys_info(session_id, posixpath.join(path, name))
            if item["is_folder"]:
                folders.append(item)
            else:
                files.append(item)
        return folders + files

    def sys_info(self, session_id, path):
        self.check_exists(path)
        details = os.stat(self.real_path(path))
        return {"name": posixpath.basename(path), "path": path, "size": self.get_size([path]),
                "is_folder": os.path.isdir(self.real_path(path)), "modified": details.st_mtime}

    def check_permission(self, session_id, path, action):
        """Afifi's security raises an error for "no". The answer False also means no."""
        refusal = "You are not allowed to " + action + " " + path + "."
        try:
            answer = self.security.sys_check_permission(session_id, path, action)
        except Exception as error:
            if type(error).__name__ == "PermissionDeniedError":
                raise AccessDeniedError(refusal)
            raise AccessDeniedError(str(error))     # for example: the session has expired
        if answer is False:
            raise AccessDeniedError(refusal)

    def check_space(self, path, more_bytes, more_items):
        used, count = self.get_usage(get_area(path))
        if more_bytes > 0 and used + more_bytes > DISK_QUOTA:
            raise FileManagementError(get_area(path) + " is full: " + size_text(used) + " of "
                                      + size_text(DISK_QUOTA) + " used. Delete some files first.")
        if more_items > 0 and count + more_items > MAX_ITEMS:
            raise FileManagementError(get_area(path) + " has too many files. The limit is " + str(MAX_ITEMS) + ".")

    def get_usage(self, area):
        paths = self.list_inside(area)
        return self.get_size(paths), len(paths)

    def get_size(self, paths):
        total = 0
        for path in paths:
            if os.path.isfile(self.real_path(path)):
                total = total + os.path.getsize(self.real_path(path))
        return total

    def check_exists(self, path):
        if not os.path.exists(self.real_path(path)):
            raise FileManagementError(path + " does not exist. It may have been moved or deleted.")

    def check_is_file(self, path):
        self.check_exists(path)
        if os.path.isdir(self.real_path(path)):
            raise FileManagementError(path + " is a folder, not a file.")

    def check_new_place(self, path):
        parent = posixpath.dirname(path)
        if posixpath.dirname(parent) == "/home":
            # Afifi's security gives each user a home folder. It is made when it is first used.
            os.makedirs(self.real_path(parent), exist_ok=True)
        if not os.path.isdir(self.real_path(parent)):
            raise FileManagementError("The folder " + parent + " does not exist.")
        if os.path.exists(self.real_path(path)):
            raise FileManagementError(path + " already exists.")

    def clean_path(self, path):
        """Find the real meaning of a path, so "/home/aya/../../etc" is checked as "/etc"."""
        check_length(path)
        clean = "/"
        for name in posixpath.normpath("/" + path.replace("\\", "/")).split("/"):
            if name == "":
                continue
            if name != name.strip() or not name.isprintable() or not set(name).isdisjoint('<>:"|?*'):
                raise FileManagementError("This name cannot be used: " + ascii(name))
            folder = self.real_path(clean)
            if os.path.exists(os.path.join(folder, name)) and name not in os.listdir(folder):
                # On a Mac, "AYA" also opens "aya". Security must see the real name.
                for stored_name in os.listdir(folder):
                    if stored_name.casefold() == name.casefold():
                        name = stored_name
            clean = posixpath.join(clean, name)
        if os.path.realpath(self.real_path(clean)) != self.real_path(clean):
            raise FileManagementError("Shortcuts are not supported.")
        return clean

    def real_path(self, path):
        return os.path.normpath(os.path.join(self.disk_folder, path.strip("/")))

    def new_temp_path(self):
        return os.path.join(self.temp_folder, uuid.uuid4().hex)

    def list_inside(self, path):
        """Return the paths of everything inside a folder. Folders come before their contents."""
        paths = []
        for folder, folder_names, file_names in os.walk(self.real_path(path)):
            for name in sorted(folder_names + file_names):
                if name not in IGNORED_NAMES:
                    paths.append(os.path.join(folder, name)[len(self.disk_folder):].replace("\\", "/"))
        return paths


def is_inside(path, folder):
    """True for the folder itself too. Upper and lower case are the same on a Mac."""
    return (path + "/").casefold().startswith((folder.rstrip("/") + "/").casefold())


def get_area(path):
    """The part of the disk that has its own limit: /home/aya, /shared, /tmp or /system."""
    parts = path.split("/")
    if parts[1] == "home":
        return "/".join(parts[:3])
    return "/" + parts[1]


def check_length(path):
    if len(path) > MAX_PATH_LENGTH:
        raise FileManagementError("This path is too long. The limit is " + str(MAX_PATH_LENGTH) + " characters.")


def check_size(size):
    if size > MAX_FILE_SIZE:
        raise FileManagementError("This file is too large. The limit is " + size_text(MAX_FILE_SIZE) + ".")


def size_text(size):
    if size < 0.1 * MB:
        return str(size) + " bytes"
    return "{:.1f} MB".format(size / MB)


def remove_from_disk(real_path):
    if os.path.isdir(real_path):
        shutil.rmtree(real_path, ignore_errors=True)
    elif os.path.exists(real_path):
        os.remove(real_path)


# ======================================================================
# PART 2: Files in use by apps (the readers-writers problem)
#
# Many apps may read a file together, but a writer needs it alone. Apps that must wait
# stand in one line, first come, first served, so nobody waits forever (no starvation).
# An app holds nothing while it waits, so apps cannot deadlock here.
#
# The scheduler gives each "file" step to handle_step(). One thread runs the steps of all
# apps, so it must be fast: a worker thread does the disk work, and the answer is "wait".
# The scheduler is never called while the lock is held.
# ======================================================================
class FileUse:
    """One app that uses a file, or waits for it."""

    def __init__(self, process, action, path, text):
        self.process_id = process.processId
        self.session_id = process.sessionId
        self.owner = process.ownerId
        self.app_name = process.processName + " #" + str(process.processId)
        self.action = action
        self.path = path
        self.text = text
        self.is_started = False
        self.timer = None

    def is_blocked_by(self, other):
        if self.action == "read" and other.action == "read":
            return False
        return is_inside(self.path, other.path) or is_inside(other.path, self.path)

    def describe(self):
        doing = {"read": "reading ", "write": "writing ", "append": "writing ", "delete": "deleting "}
        return self.app_name + " is " + doing[self.action] + posixpath.basename(self.path)


class AppFiles:
    def __init__(self, files, kernel):
        self.files = files
        self.kernel = kernel
        self.lock = threading.Lock()
        self.active = {}          # process id: the use that has its file now
        self.line = []            # the uses that wait, in order

    def handle_step(self, process, words):
        """Example: file:write:/home/aya/log.txt:hello arrives as ["write", "/home/aya/log.txt", "hello"]"""
        with self.lock:
            use = self.active.get(process.processId)
            if use is not None and use.is_started:
                return "wait"
            if use is not None:
                use.is_started = True       # it waited, and now it is its turn
        if use is None:
            use = self.read_step(process, words)
            blocker = self.get_file(use)
            if blocker is not None:
                self.log(use, use.app_name + " is waiting: " + blocker + ".")
                return "wait"
        self.files.workers.submit(self.do_work, use)
        return "wait"

    def read_step(self, process, words):
        if len(words) < 2 or words[0] not in ["read", "write", "append", "delete"]:
            raise FileManagementError("A file step is read, write, append or delete, and then a file name.")
        path = words[1]
        if path.startswith("~/"):
            path = "/home/" + process.ownerId + path[1:]      # "~" is the user's home folder
        use = FileUse(process, words[0], self.files.clean_path(path), ":".join(words[2:]))
        self.files.check_permission(use.session_id, use.path, self.files.get_permission(use.action, use.path))
        return use

    def get_file(self, use):
        """Return None if the app has the file now. Otherwise put it in line and return who is in the way."""
        with self.lock:
            for other in list(self.active.values()) + self.line:
                if use.is_blocked_by(other):
                    if use.action == "delete":
                        raise FileManagementError("The file cannot be deleted now: " + other.describe() + ".")
                    self.line.append(use)
                    use.timer = start_timer(APP_WAIT_TIMEOUT, self.give_up, use)
                    return other.describe()
            use.is_started = True
            self.active[use.process_id] = use
        return None

    def do_work(self, use):
        """Runs on a worker thread."""
        try:
            text = None
            if use.action == "write":
                text = use.text
            elif use.action == "append":
                text = use.text + "\n"
            self.files.do_action(use.session_id, use.action, use.path, text, True)
        except Exception as error:
            self.end_step(use, str(error))
            return
        start_timer(APP_STEP_SECONDS, self.end_step, use)

    def end_step(self, use, error_message=None):
        """Give the file back, let this app go on, and wake the next apps in line."""
        if self.release(use):
            self.kernel.wakeProcess(use.process_id, retryStep=False, errorMessage=error_message)
        self.wake_next()

    def give_up(self, use):
        with self.lock:
            is_waiting = use in self.line
        if is_waiting:
            self.end_step(use, "waited too long for " + posixpath.basename(use.path) + " and gave up")

    def app_ended(self, process):
        """The scheduler calls this when an app finished or was stopped."""
        with self.lock:
            uses = list(self.active.values()) + self.line
        for use in uses:
            if use.process_id == process.processId and self.release(use):
                self.log(use, use.app_name + " ended, so it gave back " + posixpath.basename(use.path) + ".")
        self.wake_next()

    def release(self, use):
        """Return True only once for each use, so an app never gets two wake-ups."""
        with self.lock:
            if use in self.line:
                self.line.remove(use)
                use.timer.cancel()
                return True
            if self.active.get(use.process_id) is use:
                del self.active[use.process_id]
                return True
        return False

    def wake_next(self):
        """Give the file to everybody in line whose turn has come. The scheduler then tries them again."""
        next_uses = []
        with self.lock:
            still_waiting = []
            for use in self.line:
                is_blocked = False
                for other in list(self.active.values()) + still_waiting:
                    if use.is_blocked_by(other):
                        is_blocked = True
                if is_blocked:
                    still_waiting.append(use)
                else:
                    use.timer.cancel()
                    self.active[use.process_id] = use
                    next_uses.append(use)
            self.line = still_waiting
        for use in next_uses:
            if self.kernel.wakeProcess(use.process_id, retryStep=True) is False and self.release(use):
                self.wake_next()  # this app was stopped in the meantime

    def refuse_if_used(self, path):
        """A person gets an answer at once, and does not stand in line."""
        with self.lock:
            for use in self.active.values():
                if is_inside(path, use.path) or is_inside(use.path, path):
                    raise FileManagementError(use.describe() + ". Try again in a moment, or stop that app.")

    def log(self, use, text):
        # The owner's name makes sure that other users do not see these file names.
        self.kernel.logEvent(text, "info", use.owner)


def start_timer(seconds, function, use):
    """The timer sleeps in its own thread, so nothing is busy waiting."""
    timer = threading.Timer(seconds, function, [use])
    timer.daemon = True
    timer.start()
    return timer


# ======================================================================
# PART 3: Buttons and panels for the GUI
# ======================================================================
console_files = None
kernel = None
open_folders = {}                 # the folder that each session has open
PLACES = ["My home folder", "/shared", "/tmp"]
SHARED_DOCUMENT = "Shared document"
NOTE_PROGRAM = "cpu:1, file:write:~/note.txt:Hello from the Note taker, cpu:2, file:read:~/note.txt, cpu:1"
SHARED_PROGRAM = ("cpu:1, file:append:~/shared document.txt:First line, cpu:1, "
                  "file:read:~/shared document.txt, cpu:1, file:append:~/shared document.txt:Last line, cpu:1")


class NoSecurity:
    """Allows everything. Used for the demo of this file and for Joe's --demo login."""

    def __init__(self, login=None):
        self.login = login

    def sys_get_current_user(self, session_id):
        if self.login is None:
            return session_id
        return self.login.sys_get_current_user(session_id)

    def allow(self, *values, permissions=None):
        return True

    sys_check_permission = allow
    sys_register_resource = allow
    sys_rename_resource = allow
    sys_remove_resource = allow


def register(console):
    """Joe's console calls this. Each command becomes a terminal command and a button."""
    global console_files
    security = console.security
    if not hasattr(security, "sys_check_permission"):
        security = NoSecurity(security)
    console_files = FileManager(STORAGE_FOLDER, security)
    atexit.register(console_files.workers.shutdown)
    connect_to_kernel()
    hint = " A name such as notes.txt means a file in the folder you have open."
    make_folder = make_command("create_folder", "Created folder ")
    make_file = make_command("create_file", "Created file ")
    delete = make_command("delete", "Deleted ")
    write = make_text_command("write", "Wrote to ")
    append = make_text_command("append", "Added text to ")
    copy = make_place_command("copy", "Copied to ")
    move = make_place_command("move", "Moved to ")
    commands = [
        ["openfolder", command_openfolder, "Open a folder", "Shows it in My files.", {"folder": PLACES}, None],
        ["ls", command_ls, "List a folder", "Shows what is inside.", None, None],
        ["mkdir", make_folder, "New folder", "Makes a folder." + hint, None, None],
        ["touch", make_file, "New file", "Makes an empty file." + hint, None, None],
        ["cat", command_cat, "Read a file", "Shows the text." + hint, None, None],
        ["write", write, "Write a file", "Replaces the text." + hint, None, "Replace all the text?"],
        ["append", append, "Add to a file", "Adds text at the end." + hint, None, None],
        ["rename", command_rename, "Rename", "Gives a new name." + hint, None, None],
        ["cp", copy, "Copy", "Copies to another place, such as /shared.", None, None],
        ["mv", move, "Move", "Moves to another place, such as /shared.", None, None],
        ["rm", delete, "Delete", "Deletes a file or a whole folder." + hint, None, "Delete this for ever?"],
        ["stat", command_stat, "File details", "Shows size and last change." + hint, None, None]]
    if kernel is not None:
        commands.append(["filefight", command_filefight, "Fight over one file",
                         "Starts 10 apps that write in one file. They must take turns.", None, "Start this attack?"])
    for name, function, title, help_text, choices, question in commands:
        console.register(name, function)
        if hasattr(console, "describe"):
            group = "Files"
            if name == "filefight":
                group = "Try to break it"
            console.describe(name, title, group, help_text, choices, question)
    if hasattr(console, "registerPanel"):
        console.registerPanel("My files", my_files_panel)
        console.registerPanel("Files", files_panel)


def connect_to_kernel():
    """Without the scheduler, all file commands still work. Only the apps are missing."""
    global kernel
    try:
        import cpu_scheduling_ipc
    except Exception as error:
        print("File management works without apps:", error)
        return
    if kernel is None:
        cpu_scheduling_ipc.addTerminationListener(app_ended)
    kernel = cpu_scheduling_ipc
    console_files.app_files = AppFiles(console_files, kernel)
    kernel.registerStepHandler("file", console_files.app_files.handle_step, "file:read:<path>")
    kernel.registerApp("Note taker", "Writes a note to your home folder, then reads it back.", NOTE_PROGRAM)
    kernel.registerApp(SHARED_DOCUMENT, "Start several copies: they take turns to write.", SHARED_PROGRAM)


def app_ended(process):
    console_files.app_files.app_ended(process)


def get_user(session_id):
    """Return the user name, and whether the user is an admin."""
    user = console_files.security.sys_get_current_user(session_id)
    if isinstance(user, dict):
        return user["username"], user["role"] == "admin"
    return user, False


def full_path(session_id, path):
    """A name without "/" at the start means an item in the folder that is open."""
    if path.strip() == "":
        raise FileManagementError("Please type a name.")
    return posixpath.join(get_open_folder(session_id), path.strip())


def get_open_folder(session_id):
    return open_folders.get(session_id, "/home/" + get_user(session_id)[0])


def run_command(session_id, action, path, value=None):
    path = full_path(session_id, path)
    if action in ["copy", "move"]:
        value = full_path(session_id, value)
        if os.path.isdir(console_files.real_path(console_files.clean_path(value))):
            value = posixpath.join(value, posixpath.basename(path))     # copy INTO this folder
    return console_files.run(session_id, action, path, value)


def command_openfolder(session_id, folder="My home folder"):
    if folder == "My home folder":
        folder = "/home/" + get_user(session_id)[0]
    run_command(session_id, "list", folder)       # this checks the permission
    if len(open_folders) > 100:
        open_folders.clear()
    open_folders[session_id] = console_files.clean_path(full_path(session_id, folder))
    return "Opened " + open_folders[session_id]


def command_ls(session_id, path="/"):
    lines = []
    for item in run_command(session_id, "list", path):
        if item["is_folder"]:
            lines.append("[folder]  " + item["name"])
        else:
            lines.append("[file]    " + item["name"] + "  (" + str(item["size"]) + " bytes)")
    return "\n".join(lines) or "This folder is empty."


def command_cat(session_id, path):
    text = run_command(session_id, "read", path)
    if len(text) > MAX_SHOWN:
        return text[:MAX_SHOWN] + "\n(Only the first part is shown.)"
    return text or "(The file is empty.)"


def make_command(action, answer):
    """Many commands only need a path. This makes one of them."""
    def command(session_id, path):
        return answer + run_command(session_id, action, path)
    return command


def make_text_command(action, answer):
    def command(session_id, path, text):
        return answer + run_command(session_id, action, path, text)
    return command


def make_place_command(action, answer):
    def command(session_id, path, new_path):
        return answer + run_command(session_id, action, path, new_path)
    return command


def command_rename(session_id, path, new_name):
    return "Renamed to " + run_command(session_id, "rename", path, new_name)


def command_stat(session_id, path):
    item = run_command(session_id, "info", path)
    return item["path"] + "\nSize: " + str(item["size"]) + " bytes\nChanged: " + time_text(item)


def command_filefight(session_id):
    return kernel.sysLaunch(session_id, SHARED_DOCUMENT, 10) + " Look at the Files panel to see them wait."


def time_text(item):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(item["modified"]))


def my_files_panel(session_id):
    """A small file browser: the open folder, and a row with buttons for each item."""
    folder = get_open_folder(session_id)
    get_user(session_id)          # stops here if the session has ended
    if not os.path.isdir(console_files.real_path(folder)):
        open_folders.pop(session_id, None)
        folder = get_open_folder(session_id)
    buttons = [["New file", "touch", {}], ["New folder", "mkdir", {}],
               ["Go up", "openfolder", {"folder": posixpath.dirname(folder)}]]
    for place in PLACES[:2]:
        buttons.append([place, "openfolder", {"folder": place}])
    rows = [{"name": folder, "size": "", "changed": "", "_actions": buttons}]
    for item in console_files.sys_list(session_id, folder)[:100]:
        path = {"path": item["path"]}
        if item["is_folder"]:
            buttons = [["Open", "openfolder", {"folder": item["path"]}]]
        else:
            buttons = [["Read", "cat", path], ["Write", "write", path]]
        buttons = buttons + [["Rename", "rename", path], ["Delete", "rm", path]]
        rows.append({"name": item["name"], "size": size_text(item["size"]), "changed": time_text(item),
                     "_actions": buttons})
    return rows


def files_panel(session_id):
    """The files in use and the disk space. Only an admin sees other users."""
    username, is_admin = get_user(session_id)
    rows = []
    app_files = console_files.app_files
    if app_files is not None:
        with app_files.lock:
            active = list(app_files.active.values())
            line = list(app_files.line)
        for use in active:
            if is_admin or use.owner == username:
                waiting = []
                for other in line:
                    if other.is_blocked_by(use):
                        waiting.append(other.app_name)
                doing = {"read": "Reading", "delete": "Deleting"}.get(use.action, "Writing")
                rows.append({"file": posixpath.basename(use.path), "app": use.app_name, "doing": doing,
                             "waiting": ", ".join(waiting) or "Nobody"})
    areas = ["/home/" + username]
    if is_admin:
        areas = ["/shared", "/tmp"]
        for name in os.listdir(console_files.real_path("/home")):
            if name not in IGNORED_NAMES:
                areas.append("/home/" + name)
    for area in areas:
        used, count = console_files.get_usage(area)
        rows.append({"file": "Disk space of " + area, "app": str(count) + " items",
                     "doing": size_text(used) + " of " + size_text(DISK_QUOTA) + " used", "waiting": ""})
    return rows


# ======================================================================
# PART 4: Demo (python3 file_management.py)
# ======================================================================
def demo():
    with tempfile.TemporaryDirectory() as folder:
        files = FileManager(folder, NoSecurity())
        for action, path, value in [
                ["write", "/home/aya/notes.txt", "Hello"], ["append", "/home/aya/notes.txt", " from Aya"],
                ["read", "/home/aya/notes.txt", None], ["copy", "/home/aya/notes.txt", "/shared/copy.txt"],
                ["rename", "/shared/copy.txt", "plan.txt"], ["delete", "/shared/plan.txt", None],
                ["read", "/shared/plan.txt", None], ["write", "/home/aya/notes.txt", "x" * (6 * MB)]]:
            try:
                print(action, path, "->", files.run("aya", action, path, value))
            except FileManagementError as error:
                print(action, path, "-> refused:", error)
        files.workers.shutdown()


if __name__ == "__main__":
    demo()
