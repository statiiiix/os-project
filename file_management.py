"""File Management part of the operating system simulation project (Aya).

How the other parts use it:
    from file_management import FileManager, FileManagementError
    files = FileManager("os_storage", security)
    files.run(session_id, "create_file", "/notes.txt")

How to see the demo in the terminal:
    python3 file_management.py

What is inside this file:
    PART 1: Errors
    PART 2: Locks              (stops two threads from changing the same file together)
    PART 3: File operations    (create, read, write, rename, copy, move, delete)
    PART 4: Worker threads     (the multithreading)
    PART 5: FileManager        (the class that the other parts use)
    PART 6: Temporary security (until the real security part is ready)
    PART 7: Commands for Joe's GUI and terminal
    PART 8: Demo
"""

import atexit
import os
import posixpath
import queue
import shutil
import tempfile
import threading
import time
import unicodedata
import uuid


# Settings
# The simulated disk is kept next to this file, wherever the program is started from.
STORAGE_FOLDER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "os_storage")
# The main folders of the disk. They match the folders in Afifi's security.
STANDARD_FOLDERS = ["home", "shared", "system", "tmp"]
# Owner: read, write, execute. Everyone else: nothing.
PRIVATE_PERMISSIONS = "rwx------"
CHUNK_SIZE = 1024 * 1024
MAX_TEXT_SIZE = 5 * 1024 * 1024
FORBIDDEN_CHARACTERS = '<>:"/\\|?*'
IGNORED_NAMES = [".DS_Store", "Thumbs.db"]

# Windows needs this flag so that it does not change the bytes. Other systems do not have it.
BINARY_FLAG = getattr(os, "O_BINARY", 0)

# The possible states of a task
WAITING = "Waiting"
RUNNING = "Running"
FINISHED = "Finished"
FAILED = "Failed"


# ======================================================================
# PART 1: Errors
# ======================================================================


class FileManagementError(Exception):
    """A file operation could not be done. The message is safe to show to the user."""


class AccessDeniedError(FileManagementError):
    """The security part did not allow the operation."""


# ======================================================================
# PART 2: Locks
#
# Two paths conflict when they are the same, or when one is inside the other.
# For example "/docs" conflicts with "/docs/notes.txt", but not with "/music".
#
# Deadlock prevention:
# In the bank accounts lab, each thread held one lock while it waited for another.
# Here a thread waits until ALL the paths it needs are free, then takes them
# together. A waiting thread never holds anything, so a deadlock cannot happen.
# ======================================================================


class PathLocks:
    def __init__(self):
        self.condition = threading.Condition()
        self.locked_paths = []

    def acquire(self, paths):
        """Wait until every path is free, then lock all of them together."""
        wanted_paths = []
        for path in paths:
            # Mac and Windows treat "Notes.txt" and "notes.txt" as the same file.
            wanted_paths.append(path.casefold())

        with self.condition:
            while self._has_conflict(wanted_paths):
                self.condition.wait()
            for path in wanted_paths:
                self.locked_paths.append(path)
        return wanted_paths

    def release(self, wanted_paths):
        """Unlock the paths and wake up the threads that are waiting."""
        with self.condition:
            for path in wanted_paths:
                self.locked_paths.remove(path)
            self.condition.notify_all()

    def _has_conflict(self, wanted_paths):
        for wanted_path in wanted_paths:
            for locked_path in self.locked_paths:
                if is_same_or_inside(wanted_path, locked_path):
                    return True
                if is_same_or_inside(locked_path, wanted_path):
                    return True
        return False


def is_same_or_inside(path, folder):
    """Return True when path is the folder itself or something inside it."""
    if path == folder:
        return True
    if folder == "/":
        return True
    return path.startswith(folder + "/")


# ======================================================================
# PART 3: File operations (the system calls)
#
# Paths look like "/docs/notes.txt". The "/" folder is the simulated disk, which
# is really a normal folder on the computer. Users can never leave that folder.
# ======================================================================


class FileManagementService:
    def __init__(self, storage_folder, security):
        """storage_folder: real folder that holds the simulated disk.
        security: the security module (or object) with the sys_... functions.
        """
        self.security = security
        self.locks = PathLocks()

        real_storage_folder = os.path.realpath(storage_folder)
        self.disk_folder = os.path.join(real_storage_folder, "disk")
        self.temp_folder = os.path.join(real_storage_folder, "temp")

        os.makedirs(self.disk_folder, exist_ok=True)
        # Half-finished copies from a program that was closed early are not needed.
        shutil.rmtree(self.temp_folder, ignore_errors=True)
        os.makedirs(self.temp_folder, exist_ok=True)

    # ------------------------------------------------------------------
    # System calls
    # ------------------------------------------------------------------

    def sys_create_file(self, session_id, path):
        """Create an empty file and return its path."""
        path = self._clean_path(path)
        self._check_permission(session_id, path, "create")

        locked_paths = self.locks.acquire([path])
        try:
            self._check_destination(path)
            real_path = self._real_path(path)
            # O_EXCL makes the call fail if the file already exists.
            flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
            file_descriptor = os.open(real_path, flags, 0o644)
            os.close(file_descriptor)
            self._register_or_undo(session_id, [path], real_path)
        finally:
            self.locks.release(locked_paths)
        return path

    def sys_create_folder(self, session_id, path):
        """Create an empty folder and return its path."""
        path = self._clean_path(path)
        self._check_permission(session_id, path, "create")

        locked_paths = self.locks.acquire([path])
        try:
            self._check_destination(path)
            real_path = self._real_path(path)
            os.mkdir(real_path)
            self._register_or_undo(session_id, [path], real_path)
        finally:
            self.locks.release(locked_paths)
        return path

    def sys_read_file(self, session_id, path):
        """Return the text inside a file."""
        path = self._clean_path(path)
        self._check_permission(session_id, path, "read")

        locked_paths = self.locks.acquire([path])
        try:
            self._check_is_file(path)
            real_path = self._real_path(path)
            if os.path.getsize(real_path) > MAX_TEXT_SIZE:
                raise FileManagementError("This file is too large to open as text (limit is 5 MB).")
            data = self._read_all_bytes(real_path)
        finally:
            self.locks.release(locked_paths)

        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            raise FileManagementError("This is not a text file, so it cannot be opened here.")

    def sys_write_file(self, session_id, path, text):
        """Replace all the text of a file. Return its path."""
        return self._write_text(session_id, path, text, append=False)

    def sys_append_file(self, session_id, path, text):
        """Add text to the end of a file. Return its path."""
        return self._write_text(session_id, path, text, append=True)

    def _write_text(self, session_id, path, text, append):
        path = self._clean_path(path)
        self._check_permission(session_id, path, "write")
        data = text.encode("utf-8")

        locked_paths = self.locks.acquire([path])
        try:
            self._check_is_file(path)
            real_path = self._real_path(path)
            if append:
                self._write_all_bytes(real_path, os.O_WRONLY | os.O_APPEND, data)
            else:
                self._replace_file_content(real_path, data)
        finally:
            self.locks.release(locked_paths)
        return path

    def sys_rename(self, session_id, path, new_name):
        """Give a file or folder a new name in the same folder. Return the new path."""
        path = self._clean_path(path)
        self._check_permission(session_id, path, "rename")

        self._check_not_root(path)
        self.check_name(new_name)
        new_path = posixpath.join(posixpath.dirname(path), new_name)
        if new_path == path:
            raise FileManagementError("The new name is the same as the old name.")

        self._change_path(path, new_path)
        return new_path

    def sys_move(self, session_id, path, new_path):
        """Move a file or folder. new_path is the full new path, including the name."""
        path = self._clean_path(path)
        self._check_permission(session_id, path, "move")
        new_path = self._clean_path(new_path)
        self._check_permission(session_id, new_path, "create")

        self._check_not_root(path)
        if new_path == path:
            raise FileManagementError("The item is already in this folder.")
        if is_same_or_inside(new_path, path):
            raise FileManagementError("A folder cannot be moved into itself.")

        self._change_path(path, new_path)
        return new_path

    def sys_copy(self, session_id, path, new_path, report_progress=None):
        """Copy a file or a whole folder. new_path is the full path of the copy.

        report_progress is an optional function. It receives a number from 0 to 100.
        """
        path = self._clean_path(path)
        self._check_permission(session_id, path, "copy")
        new_path = self._clean_path(new_path)
        self._check_permission(session_id, new_path, "create")

        self._check_not_root(path)
        if is_same_or_inside(new_path, path):
            raise FileManagementError("An item cannot be copied onto itself or into itself.")

        # The copy is built in the temp folder and only appears when it is complete.
        temp_path = self._new_temp_path()
        locked_paths = self.locks.acquire([path, new_path])
        try:
            self._check_exists(path)
            self._check_destination(new_path)

            inside_paths = self._list_inside(path)
            for inside_path in inside_paths:
                self._check_permission(session_id, inside_path, "copy")

            self._copy_to_temp(path, inside_paths, temp_path, report_progress)
            real_new_path = self._real_path(new_path)
            os.rename(temp_path, real_new_path)

            created_paths = [new_path]
            for inside_path in inside_paths:
                created_paths.append(new_path + inside_path[len(path):])
            self._register_or_undo(session_id, created_paths, real_new_path)
        finally:
            self.locks.release(locked_paths)
            self._remove_real_item(temp_path)
        return new_path

    def sys_delete(self, session_id, path):
        """Delete a file, or a folder with everything inside it."""
        path = self._clean_path(path)
        self._check_permission(session_id, path, "delete")
        self._check_not_root(path)

        locked_paths = self.locks.acquire([path])
        try:
            self._check_exists(path)

            # Check everything first, so that nothing is deleted if one item is not allowed.
            inside_paths = self._list_inside(path)
            for inside_path in inside_paths:
                self._check_permission(session_id, inside_path, "delete")

            # Moving the item away first makes it disappear in one step.
            temp_path = self._new_temp_path()
            os.rename(self._real_path(path), temp_path)

            inside_paths.reverse()
            for inside_path in inside_paths:
                self.security.sys_remove_resource(inside_path)
            self.security.sys_remove_resource(path)
        finally:
            self.locks.release(locked_paths)

        self._remove_real_item(temp_path)
        return path

    def sys_list_folder(self, session_id, path):
        """Return a list of dictionaries, one for each item. Folders come first.

        Seeing the names does not need a permission. Opening a file does.
        """
        path = self._clean_path(path)
        real_path = self._real_path(path)
        is_new_home_folder = posixpath.dirname(path) == "/home" and os.path.isdir(self._real_path("/home"))
        if not os.path.isdir(real_path) and is_new_home_folder:
            # A home folder that has not been used yet is simply empty.
            return []
        if not os.path.isdir(real_path):
            raise FileManagementError("The folder " + path + " does not exist.")

        folders = []
        files = []
        with os.scandir(real_path) as entries:
            for entry in entries:
                if entry.name in IGNORED_NAMES or entry.is_symlink():
                    continue
                try:
                    details = entry.stat()
                except FileNotFoundError:
                    # Another thread removed this item a moment ago.
                    continue

                item_path = posixpath.join(path, entry.name)
                item = make_item(item_path, entry.is_dir(), details)
                if item["is_folder"]:
                    folders.append(item)
                else:
                    files.append(item)

        folders.sort(key=get_sort_name)
        files.sort(key=get_sort_name)
        return folders + files

    def sys_get_info(self, session_id, path):
        """Return one dictionary with the details of a file or folder.

        It is also the way to check that something exists.
        """
        path = self._clean_path(path)
        self._check_exists(path)
        real_path = self._real_path(path)
        return make_item(path, os.path.isdir(real_path), os.stat(real_path))

    # ------------------------------------------------------------------
    # Security
    # ------------------------------------------------------------------

    def _check_permission(self, session_id, path, action):
        """Ask the security part.

        Afifi's security raises an error when the answer is no, and returns a message
        when the answer is yes. The answer False also means no.
        """
        try:
            answer = self.security.sys_check_permission(session_id, path, action)
        except Exception as error:
            raise AccessDeniedError(str(error))
        if answer is False:
            raise AccessDeniedError("You do not have permission to " + action + " " + path + ".")

    def _register_or_undo(self, session_id, paths, real_path):
        """Tell security who owns the new items. If that fails, remove the new items."""
        try:
            for path in paths:
                if path.startswith("/home/"):
                    # Things in a home folder are private: only the owner can use them.
                    self.security.sys_register_resource(session_id, path, permissions=PRIVATE_PERMISSIONS)
                else:
                    self.security.sys_register_resource(session_id, path)
        except Exception as error:
            self._remove_real_item(real_path)
            raise AccessDeniedError(str(error))

    # ------------------------------------------------------------------
    # Checks
    # ------------------------------------------------------------------

    def _check_not_root(self, path):
        if path == "/":
            raise FileManagementError("This cannot be done to the main folder of the disk.")

    def _check_exists(self, path):
        if not os.path.exists(self._real_path(path)):
            raise FileManagementError(path + " does not exist. It may have been moved or deleted.")

    def _check_is_file(self, path):
        self._check_exists(path)
        if not os.path.isfile(self._real_path(path)):
            raise FileManagementError(path + " is a folder, not a file.")

    def _check_destination(self, path):
        """A new item needs a good name, an existing parent folder and a free place."""
        self._check_not_root(path)
        self.check_name(posixpath.basename(path))
        parent = posixpath.dirname(path)
        self._make_home_folder_if_needed(parent)
        if not os.path.isdir(self._real_path(parent)):
            raise FileManagementError("The folder " + parent + " does not exist.")
        if os.path.exists(self._real_path(path)):
            raise FileManagementError(path + " already exists.")

    def _make_home_folder_if_needed(self, path):
        """Afifi's security gives every new user a home folder, such as /home/aya.

        It only exists in the security records, so it is made on the disk the first
        time it is used. The permission was already checked before this is called.
        """
        if posixpath.dirname(path) != "/home":
            return
        if not os.path.isdir(self._real_path("/home")):
            return
        real_path = self._real_path(path)
        if not os.path.isdir(real_path):
            os.makedirs(real_path, exist_ok=True)

    def create_standard_folders(self):
        """Make the folders that Afifi's security already knows about.

        This is like formatting a new disk, so it does not ask security.
        """
        for name in STANDARD_FOLDERS:
            os.makedirs(self._real_path("/" + name), exist_ok=True)

    def check_name(self, name):
        if name.strip() == "":
            raise FileManagementError("The name cannot be empty.")
        if name != name.strip() or name.endswith("."):
            raise FileManagementError("The name cannot start or end with a space, or end with a dot.")
        if len(name.encode("utf-8")) > 255:
            raise FileManagementError("The name is too long.")
        if name in IGNORED_NAMES:
            raise FileManagementError("This name is used by the computer. Please choose another one.")
        for character in name:
            if character in FORBIDDEN_CHARACTERS or ord(character) < 32:
                raise FileManagementError("The name cannot contain any of these: " + FORBIDDEN_CHARACTERS)

    # ------------------------------------------------------------------
    # Paths
    # ------------------------------------------------------------------

    def _clean_path(self, path):
        """Turn the path into one standard form, such as "/docs/notes.txt".

        This must happen before the permission check. Otherwise "/docs/../secret"
        or a different letter case could be used to trick the security part.
        """
        if "\0" in path:
            raise FileManagementError("The path is not valid.")
        path = path.replace("\\", "/")
        normal_path = posixpath.normpath("/" + path.lstrip("/"))

        clean_path = "/"
        real_path = self.disk_folder
        for name in normal_path.split("/"):
            if name == "":
                continue
            name = self._find_real_name(real_path, name)
            clean_path = posixpath.join(clean_path, name)
            real_path = os.path.join(real_path, name)

        # A shortcut (symbolic link) could point outside the disk, so it is refused.
        if os.path.realpath(real_path) != real_path:
            raise FileManagementError("Shortcuts are not supported.")
        return clean_path

    def _find_real_name(self, real_folder, name):
        """Return the name exactly as the disk stores it, with the same letter case."""
        if not os.path.lexists(os.path.join(real_folder, name)):
            return name
        stored_names = os.listdir(real_folder)
        if name in stored_names:
            return name
        for stored_name in stored_names:
            if make_comparable(stored_name) == make_comparable(name):
                return stored_name
        return name

    def _real_path(self, path):
        """Change a path of the simulation into a path on the computer."""
        if path == "/":
            return self.disk_folder
        parts = path.strip("/").split("/")
        return os.path.join(self.disk_folder, *parts)

    def _new_temp_path(self):
        return os.path.join(self.temp_folder, uuid.uuid4().hex)

    def _list_inside(self, path):
        """Return the paths of everything inside a folder. Parents come before children."""
        inside_paths = []
        folders_to_visit = [path]
        while len(folders_to_visit) > 0:
            folder = folders_to_visit.pop()
            real_folder = self._real_path(folder)
            if not os.path.isdir(real_folder):
                continue
            for name in os.listdir(real_folder):
                real_item = os.path.join(real_folder, name)
                if name in IGNORED_NAMES or os.path.islink(real_item):
                    continue
                inside_path = posixpath.join(folder, name)
                inside_paths.append(inside_path)
                if os.path.isdir(real_item):
                    folders_to_visit.append(inside_path)
        return inside_paths

    # ------------------------------------------------------------------
    # Work on the real disk
    # ------------------------------------------------------------------

    def _change_path(self, path, new_path):
        """Used by both rename and move."""
        locked_paths = self.locks.acquire([path, new_path])
        try:
            self._check_exists(path)
            real_path = self._real_path(path)
            real_new_path = self._real_path(new_path)

            # On a Mac, "notes.txt" to "Notes.txt" is the same file, and that is allowed.
            only_case_changes = False
            if os.path.exists(real_new_path):
                only_case_changes = os.path.samefile(real_path, real_new_path)
            if not only_case_changes:
                self._check_destination(new_path)

            inside_paths = self._list_inside(path)
            os.rename(real_path, real_new_path)

            # The path of every item inside a folder also changes.
            inside_paths.reverse()
            for inside_path in inside_paths:
                new_inside_path = new_path + inside_path[len(path):]
                self.security.sys_rename_resource(inside_path, new_inside_path)
            self.security.sys_rename_resource(path, new_path)
        finally:
            self.locks.release(locked_paths)

    def _read_all_bytes(self, real_path):
        """Use the read() system call until it returns nothing, which means end of file."""
        file_descriptor = os.open(real_path, os.O_RDONLY | BINARY_FLAG)
        try:
            content = bytearray()
            chunk = os.read(file_descriptor, CHUNK_SIZE)
            while len(chunk) > 0:
                content.extend(chunk)
                chunk = os.read(file_descriptor, CHUNK_SIZE)
        finally:
            os.close(file_descriptor)
        return bytes(content)

    def _write_all_bytes(self, real_path, flags, data):
        file_descriptor = os.open(real_path, flags | BINARY_FLAG, 0o644)
        try:
            self._write_to_descriptor(file_descriptor, data)
        finally:
            os.close(file_descriptor)

    def _write_to_descriptor(self, file_descriptor, data):
        """write() may write only a part of the data, so repeat until all is written."""
        remaining_data = memoryview(data)
        while len(remaining_data) > 0:
            bytes_written = os.write(file_descriptor, remaining_data)
            remaining_data = remaining_data[bytes_written:]

    def _replace_file_content(self, real_path, data):
        """Write a new file, then swap it in. The old text is safe if writing fails."""
        temp_path = self._new_temp_path()
        try:
            self._write_all_bytes(temp_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, data)
            os.replace(temp_path, real_path)
        finally:
            self._remove_real_item(temp_path)

    def _copy_to_temp(self, path, inside_paths, temp_path, report_progress):
        all_paths = [path] + inside_paths
        total_size = 0
        for item_path in all_paths:
            real_item = self._real_path(item_path)
            if os.path.isfile(real_item):
                total_size = total_size + os.path.getsize(real_item)

        copied_size = 0
        for item_path in all_paths:
            real_item = self._real_path(item_path)
            real_copy = temp_path + item_path[len(path):]
            if os.path.isdir(real_item):
                os.mkdir(real_copy)
            else:
                copied_size = self._copy_one_file(
                    real_item, real_copy, copied_size, total_size, report_progress
                )

    def _copy_one_file(self, real_item, real_copy, copied_size, total_size, report_progress):
        """Copy in chunks, so a very large file never fills the memory."""
        source = os.open(real_item, os.O_RDONLY | BINARY_FLAG)
        try:
            flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY | BINARY_FLAG
            target = os.open(real_copy, flags, 0o644)
            try:
                chunk = os.read(source, CHUNK_SIZE)
                while len(chunk) > 0:
                    self._write_to_descriptor(target, chunk)
                    copied_size = copied_size + len(chunk)
                    if report_progress is not None and total_size > 0:
                        report_progress(min(100, copied_size * 100 // total_size))
                    chunk = os.read(source, CHUNK_SIZE)
            finally:
                os.close(target)
        finally:
            os.close(source)
        return copied_size

    def _remove_real_item(self, real_path):
        if os.path.isdir(real_path):
            shutil.rmtree(real_path, ignore_errors=True)
        elif os.path.exists(real_path):
            os.remove(real_path)


def make_item(path, is_folder, details):
    """Describe one file or folder. "modified" is in seconds, like time.time()."""
    item = {}
    item["name"] = posixpath.basename(path)
    item["path"] = path
    item["is_folder"] = is_folder
    item["size"] = details.st_size
    if is_folder:
        item["size"] = 0
    item["modified"] = details.st_mtime
    return item


def get_sort_name(item):
    return item["name"].casefold()


def make_comparable(name):
    """Make names equal when they differ only in letter case or accent encoding."""
    return unicodedata.normalize("NFC", name).casefold()


# ======================================================================
# PART 4: Worker threads
#
# 1. submit() puts a task in a queue and returns immediately.
# 2. A free worker thread takes the task and runs it.
# 3. The worker saves the result in the task and marks it as done.
# ======================================================================


class FileTask:
    """One file operation, with its current status and its result."""

    def __init__(self, task_id, action, session_id, path, function, arguments, shows_progress):
        self.task_id = task_id
        self.action = action
        self.session_id = session_id
        self.path = path
        self.function = function
        self.arguments = arguments
        self.shows_progress = shows_progress

        self.status = WAITING
        self.progress = 0
        self.worker_name = ""
        self.seconds = 0
        self.result = None
        self.error = None
        self.error_message = ""
        self.done_event = threading.Event()

    def is_done(self):
        """True when the task is finished or failed. This never waits."""
        return self.done_event.is_set()

    def wait_for_result(self):
        """Wait until the task is done. Return its result, or raise its error."""
        self.done_event.wait()
        if self.error is not None:
            raise self.error
        return self.result

    def set_progress(self, percent):
        self.progress = percent


class FileTaskManager:
    def __init__(self, worker_count):
        self.waiting_tasks = queue.Queue()
        self.listeners = []
        self.next_task_id = 1
        self.is_stopped = False
        self.submit_lock = threading.Lock()
        self.workers = []

        for number in range(1, worker_count + 1):
            worker = threading.Thread(
                target=self._work, name="File worker " + str(number), daemon=True
            )
            self.workers.append(worker)
            worker.start()

    def submit(self, action, session_id, path, function, arguments, shows_progress=False):
        """Add a task. arguments is the list of values to give to the function."""
        with self.submit_lock:
            if self.is_stopped:
                raise FileManagementError("The file manager is closed.")
            task = FileTask(self.next_task_id, action, session_id, path,
                            function, arguments, shows_progress)
            self.next_task_id = self.next_task_id + 1
            self.waiting_tasks.put(task)
        return task

    def add_listener(self, function):
        self.listeners.append(function)

    def stop(self, seconds_to_wait=5):
        """Finish the tasks that were already submitted, then end the workers."""
        with self.submit_lock:
            if self.is_stopped:
                return
            self.is_stopped = True
            for worker in self.workers:
                # None tells one worker to stop.
                self.waiting_tasks.put(None)

        end_time = time.monotonic() + seconds_to_wait
        for worker in self.workers:
            time_left = end_time - time.monotonic()
            worker.join(max(0, time_left))

    def _work(self):
        """Every worker thread runs this loop."""
        while True:
            task = self.waiting_tasks.get()
            if task is None:
                return
            self._run_task(task)
            self._tell_listeners(task)
            task.done_event.set()

    def _run_task(self, task):
        task.worker_name = threading.current_thread().name
        task.status = RUNNING
        start_time = time.perf_counter()
        try:
            if task.shows_progress:
                task.result = task.function(*task.arguments, report_progress=task.set_progress)
            else:
                task.result = task.function(*task.arguments)
        except FileManagementError as error:
            task.error = error
        except OSError as error:
            # For example: the real disk is full.
            task.error = FileManagementError("The computer reported a problem: " + str(error.strerror))
        except Exception as error:
            # One bad task must never end the worker thread.
            task.error = FileManagementError("Unexpected problem: " + str(error))

        task.seconds = time.perf_counter() - start_time
        if task.error is None:
            task.status = FINISHED
        else:
            task.error_message = str(task.error)
            task.status = FAILED

    def _tell_listeners(self, task):
        for listener in self.listeners:
            try:
                listener(task)
            except Exception as error:
                print("A file task listener failed:", error)


# ======================================================================
# PART 5: FileManager (the class that the other parts use)
#
# run()   waits for the result. Best for code outside the GUI.
# start() returns immediately.  Best for the GUI, because the window does not freeze.
# ======================================================================


class FileManager:
    def __init__(self, storage_folder, security, worker_count=4):
        """storage_folder: the real folder that will hold the simulated disk.
        security: the security module, with the four sys_... functions.
        """
        self.service = FileManagementService(storage_folder, security)
        self.task_manager = FileTaskManager(worker_count)

        # The name of every action, and the system call that does it.
        self.actions = {
            "create_file": self.service.sys_create_file,
            "create_folder": self.service.sys_create_folder,
            "read": self.service.sys_read_file,
            "write": self.service.sys_write_file,
            "append": self.service.sys_append_file,
            "rename": self.service.sys_rename,
            "copy": self.service.sys_copy,
            "move": self.service.sys_move,
            "delete": self.service.sys_delete,
            "list": self.service.sys_list_folder,
            "info": self.service.sys_get_info,
        }

    def start(self, session_id, action, path, value=None):
        """Start an action on a worker thread and return its task immediately.

        value is the extra information that some actions need:
            write, append: the text
            rename:        the new name
            copy, move:    the full new path
        """
        if action not in self.actions:
            raise FileManagementError("Unknown file action: " + str(action))

        arguments = [session_id, path]
        if action in ["write", "append", "rename", "copy", "move"]:
            if value is None:
                raise FileManagementError("The action " + action + " needs a value.")
            arguments.append(value)

        shows_progress = action == "copy"
        return self.task_manager.submit(
            action, session_id, path, self.actions[action], arguments, shows_progress
        )

    def run(self, session_id, action, path, value=None):
        """Do an action, wait for it, and return the result.

        Raises FileManagementError if it fails. The message can be shown to the user.
        """
        task = self.start(session_id, action, path, value)
        return task.wait_for_result()

    def add_listener(self, function):
        """Call function(task) after every action. Useful for a history or for AI.

        It is called from a worker thread, so it must not touch the GUI.
        """
        self.task_manager.add_listener(function)

    def stop(self):
        """Call this once, when the operating system closes."""
        self.task_manager.stop()


# ======================================================================
# PART 6: Temporary security (delete it when Afifi's part is ready)
#
# Rule used here: an item can only be used by the session that created it.
# Items that nobody registered can be used by everyone.
# ======================================================================


class TemporarySecurity:
    def __init__(self):
        self.owners = {}
        self.owners_lock = threading.Lock()

    def sys_check_permission(self, session_id, path, action):
        with self.owners_lock:
            if path not in self.owners:
                return True
            return self.owners[path] == session_id

    def sys_register_resource(self, session_id, path, permissions=None):
        """This temporary version only remembers the owner, not the permissions."""
        with self.owners_lock:
            self.owners[path] = session_id

    def sys_rename_resource(self, old_path, new_path):
        with self.owners_lock:
            if old_path in self.owners:
                self.owners[new_path] = self.owners.pop(old_path)

    def sys_remove_resource(self, path):
        with self.owners_lock:
            if path in self.owners:
                del self.owners[path]


# ======================================================================
# PART 7: Commands for Joe's GUI and terminal
#
# Joe's console loads this file with:  --services file_management
# Then it calls register(console). Every command below becomes a terminal
# command and a GUI button. Joe's console gives each one the session_id.
# ======================================================================

console_files = None


def register(console):
    """Called by Joe's console. It adds the file commands."""
    global console_files
    security = console.security
    if not hasattr(security, "sys_check_permission"):
        # Joe's --demo login has no file permissions, so use the temporary security.
        security = TemporarySecurity()
    console_files = FileManager(STORAGE_FOLDER, security)
    console_files.service.create_standard_folders()
    atexit.register(console_files.stop)

    console.register("ls", command_ls)
    console.register("mkdir", command_mkdir)
    console.register("touch", command_touch)
    console.register("cat", command_cat)
    console.register("write", command_write)
    console.register("append", command_append)
    console.register("rename", command_rename)
    console.register("cp", command_cp)
    console.register("mv", command_mv)
    console.register("rm", command_rm)
    console.register("stat", command_stat)


def command_ls(session_id, path="/"):
    """List a folder."""
    items = console_files.run(session_id, "list", path)
    if len(items) == 0:
        return "This folder is empty."
    lines = []
    for item in items:
        if item["is_folder"]:
            lines.append("[folder]  " + item["name"])
        else:
            lines.append("[file]    " + item["name"] + "  (" + str(item["size"]) + " bytes)")
    return "\n".join(lines)


def command_mkdir(session_id, path):
    """Create a folder."""
    return "Created folder " + console_files.run(session_id, "create_folder", path)


def command_touch(session_id, path):
    """Create an empty file."""
    return "Created file " + console_files.run(session_id, "create_file", path)


def command_cat(session_id, path):
    """Show the text of a file."""
    text = console_files.run(session_id, "read", path)
    if text == "":
        return "(The file is empty.)"
    return text


def command_write(session_id, path, text):
    """Replace the text of a file."""
    return "Wrote to " + console_files.run(session_id, "write", path, text)


def command_append(session_id, path, text):
    """Add text to the end of a file."""
    return "Added text to " + console_files.run(session_id, "append", path, text)


def command_rename(session_id, path, new_name):
    """Rename a file or folder."""
    return "Renamed to " + console_files.run(session_id, "rename", path, new_name)


def command_cp(session_id, path, new_path):
    """Copy a file or folder."""
    return "Copied to " + console_files.run(session_id, "copy", path, new_path)


def command_mv(session_id, path, new_path):
    """Move a file or folder."""
    return "Moved to " + console_files.run(session_id, "move", path, new_path)


def command_rm(session_id, path):
    """Delete a file or folder."""
    return "Deleted " + console_files.run(session_id, "delete", path)


def command_stat(session_id, path):
    """Show the details of a file or folder."""
    item = console_files.run(session_id, "info", path)
    kind = "file"
    if item["is_folder"]:
        kind = "folder"
    modified = time.strftime("%Y-%m-%d %H:%M", time.localtime(item["modified"]))
    lines = [
        "Path:     " + item["path"],
        "Type:     " + kind,
        "Size:     " + str(item["size"]) + " bytes",
        "Modified: " + modified,
    ]
    return "\n".join(lines)


# ======================================================================
# PART 8: Demo (it only runs with: python3 file_management.py)
#
# It uses a temporary disk, so it can be run many times.
# ======================================================================


def print_title(title):
    print()
    print("---", title, "---")


def print_folder(files, path):
    print("Inside", path)
    for item in files.run("aya", "list", path):
        kind = "file"
        if item["is_folder"]:
            kind = "folder"
        print("   ", kind, item["name"], item["size"], "bytes")


def show_operations(files):
    print_title("1. File operations")
    files.run("aya", "create_folder", "/docs")
    files.run("aya", "create_file", "/notes.txt")
    files.run("aya", "write", "/notes.txt", "Hello")
    files.run("aya", "append", "/notes.txt", " from the file manager")
    print("Text read from /notes.txt:", files.run("aya", "read", "/notes.txt"))

    files.run("aya", "copy", "/notes.txt", "/copy.txt")
    files.run("aya", "rename", "/copy.txt", "plan.txt")
    files.run("aya", "move", "/plan.txt", "/docs/plan.txt")
    print_folder(files, "/")
    print_folder(files, "/docs")

    files.run("aya", "delete", "/docs")
    print("After deleting /docs:")
    print_folder(files, "/")


def show_security_and_errors(files):
    print_title("2. Security and errors")
    try:
        files.run("guest", "read", "/notes.txt")
    except FileManagementError as error:
        print("Guest was refused:", error)
    try:
        files.run("aya", "read", "/missing.txt")
    except FileManagementError as error:
        print("Missing file:", error)


def show_threads(files):
    print_title("3. Multithreading")
    big_file = os.path.join(files.service.disk_folder, "big.bin")
    with open(big_file, "wb") as file:
        for number in range(300):
            file.write(os.urandom(1024 * 1024))

    print("Copying a 300 MB file in the background, and creating files at the same time:")
    copy_task = files.start("aya", "copy", "/big.bin", "/big copy.bin")
    small_tasks = []
    for number in range(1, 6):
        small_tasks.append(files.start("aya", "create_file", "/small" + str(number) + ".txt"))

    for task in small_tasks:
        task.wait_for_result()
        print("   ", task.action, task.path, "done by", task.worker_name)
    while not copy_task.is_done():
        print("    copy is at", copy_task.progress, "%")
        time.sleep(0.05)
    print("    copy", copy_task.status, "by", copy_task.worker_name)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as temporary_folder:
        file_manager = FileManager(temporary_folder, TemporarySecurity())
        show_operations(file_manager)
        show_security_and_errors(file_manager)
        show_threads(file_manager)
        file_manager.stop()
