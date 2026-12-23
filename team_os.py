"""Starts the app that people download. From the code, use: python3 -m gui gui --services team_services

The program folder of a downloaded app may be read-only, so accounts and files are kept in the user's own folder:
    Windows  %LOCALAPPDATA%\\Team OS
    Mac      ~/Library/Application Support/Team OS

"--self-test" signs in, opens every page and stops. The build uses it to check the finished app.
"""
import multiprocessing
import os
import sys
import tempfile
import traceback
from pathlib import Path


def data_folder():
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / "Team OS"


def load(folder):
    """The console with every service, keeping its data in this folder."""
    folder.mkdir(parents=True, exist_ok=True)
    os.environ["OS_SECURITY_DB"] = str(folder / "os_security.db")      # before security.py is loaded
    import file_management
    file_management.STORAGE_FOLDER = str(folder / "os_storage")
    import security
    import team_services
    from gui.core import Console
    console = Console(security)
    team_services.register(console)
    return console


def self_test(report):
    """Use the app like a person would. Returns 0 if everything opens."""
    from time import monotonic
    from PySide6.QtWidgets import QApplication
    from gui import theme
    from gui.gui import KEY, Window

    app = QApplication([])
    theme.apply(app)
    console = load(Path(tempfile.mkdtemp()))
    window = Window(console, "Team OS")
    window.show()

    def wait(ready):
        end = monotonic() + 60
        while not ready():
            app.processEvents()
            if monotonic() > end:
                raise TimeoutError("The app did not answer.")

    window.username.setText("admin")
    window.password.setText("Admin@123")
    window.sign_in()
    wait(lambda: window.view == "home")
    pages = [key for key in (item.data(0, KEY) for item in window.menu.items()) if not key.startswith("group:")]
    for page in pages:
        window.open_page(page)
        wait(lambda: window.pending == 0)
    missing = {"cat", "io", "launch", "users", "Process Sync"} - set(pages)
    if missing:
        raise RuntimeError(f"Not in the menu: {missing}")
    from sklearn.ensemble import IsolationForest, RandomForestRegressor     # the AI parts need these
    IsolationForest(n_estimators=5).fit([[0.0], [1.0]])
    RandomForestRegressor(n_estimators=5).fit([[0.0], [1.0]], [0.0, 1.0])
    window.close()
    console.invoke("logout", {})
    report(f"OK: {len(pages)} pages")


def main():
    if "--self-test" in sys.argv:
        # A Windows app has no console to print to, so the result can also go to a file.
        place = sys.argv[sys.argv.index("--self-test") + 1:]

        def report(text):
            if place:
                Path(place[0]).write_text(text, encoding="utf-8")
            elif sys.stdout:
                print(text)

        try:
            self_test(report)
        except Exception:
            report(traceback.format_exc())
            return 1
        return 0

    from gui.gui import open_window
    console = load(data_folder())
    try:
        open_window(console, "Team OS")
    finally:
        if console.session_id is not None:
            console.invoke("logout", {})
    return 0


if __name__ == "__main__":
    multiprocessing.freeze_support()
    sys.exit(main())
