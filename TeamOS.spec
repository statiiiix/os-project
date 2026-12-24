# Builds the app for the computer that it runs on:  pyinstaller TeamOS.spec
import sys

# team_services.py loads these by name, so PyInstaller cannot find them by itself.
SERVICES = ["security", "cpu_scheduling_ipc", "memory_management", "file_management", "io_service", "process_sync_ai", "sync", "sync_panel"]

a = Analysis(
    ["team_os.py"],
    datas=[("gui/assets", "gui/assets"), ("process_sync/models", "process_sync/models")],
    hiddenimports=SERVICES + ["sklearn.ensemble"],
    excludes=["tkinter", "matplotlib", "pandas", "PIL", "IPython", "pytest"],
)
exe = EXE(PYZ(a.pure), a.scripts, exclude_binaries=True, name="Team OS", console=False, icon="gui/assets/icon.png")
folder = COLLECT(exe, a.binaries, a.datas, name="Team OS")
if sys.platform == "darwin":
    app = BUNDLE(folder, name="Team OS.app", icon="gui/assets/icon.png", bundle_identifier="org.teamos.simulator",
                 info_plist={"NSHighResolutionCapable": True})
