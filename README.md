# Team OS Simulator

Mini operating system for a university project. Needs Python 3.10+.

```bash
pip3 install -r security_service/requirements.txt
python3 -m gui gui --services team_services    # window
python3 -m gui cli --services team_services    # terminal
```

First sign-in: `admin` / `Admin@123`. Type `help` to list the commands.

| Part | Code | Console module | Docs |
|---|---|---|---|
| Interface (GUI and CLI) | `gui/` | - | [gui/README.md](gui/README.md) |
| Security | `security_service/` | `security.py` | [security_service/README.md](security_service/README.md) |
| File management | `file_management.py` | `file_management.py` | [FILE_MANAGEMENT.md](FILE_MANAGEMENT.md) |
| I/O management | `io_management/` | `io_service.py` | [io_management/README.md](io_management/README.md) |
| Process synchronization | `process_sync/` | `sync.py` | [process_sync/README.md](process_sync/README.md) |

`team_services.py` loads all of them into one console.

## Tests

```bash
python3 -m unittest discover -s tests
python3 -m unittest security_service.test_security_service
```
