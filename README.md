# Team OS Simulator

Mini operating system for a university project, for Mac and Windows.

## Download the app

Get the file for your computer from [Releases](https://github.com/statiiiix/os-project/releases). You do not need Python.

| Computer | File | Start it |
|---|---|---|
| Windows | `TeamOS-Windows.zip` | Right-click the zip, choose **Extract All**, then open `Team OS.exe` in the new folder |
| Mac with an M chip | `TeamOS-Mac-Apple-Silicon.zip` | Open the zip, then `Team OS` |
| Mac with an Intel chip | `TeamOS-Mac-Intel.zip` | Open the zip, then `Team OS` |

The app is not signed with a paid certificate, so the first time your computer warns you. On Windows, choose
**More info**, then **Run anyway**. On a Mac, right-click the app and choose **Open**, or allow it in
**System Settings > Privacy & Security**.

First sign-in: `admin` / `Admin@123`. Your accounts and files stay on your own computer.

## Run it from the code

Needs Python 3.10+. On Windows, type `python` instead of `python3`.

```bash
python3 -m pip install -r requirements.txt
python3 -m gui gui --services team_services    # window
python3 -m gui cli --services team_services    # terminal
```

Type `help` to list the commands.

| Part | Code | Console module | Docs |
|---|---|---|---|
| Interface (GUI and CLI) | `gui/` | - | [gui/README.md](gui/README.md) |
| Security | `security_service/` | `security.py` | [security_service/README.md](security_service/README.md) |
| CPU scheduling and IPC | `cpu_scheduling_ipc.py` | `cpu_scheduling_ipc.py` | [CPU_SCHEDULING_IPC.md](CPU_SCHEDULING_IPC.md) |
| Memory management | `memory_management.py` | `memory_management.py` | - |
| File management | `file_management.py` | `file_management.py` | [FILE_MANAGEMENT.md](FILE_MANAGEMENT.md) |
| I/O management | `io_management/` | `io_service.py` | [io_management/README.md](io_management/README.md) |
| Process synchronization | `process_sync/`, `process_sync_ai.py` | `sync.py` | [process_sync/README.md](process_sync/README.md) |

`team_services.py` loads all of them into one console.

## Make a new download

Push a tag, and GitHub builds the three files and puts them on the Releases page (`.github/workflows/build.yml`):

```bash
git tag v1.0
git push origin v1.0
```

To build only for your own computer: `python3 -m pip install pyinstaller pillow`, then `pyinstaller TeamOS.spec`.

## Tests

```bash
python3 -m unittest discover -s tests
python3 -m unittest security_service.test_security_service
```
