# New Team OS interface in Qt

**Why.** The Tkinter window looks dated: the wallpaper is drawn twice, buttons and menus use an old theme, and it is
hard to see where you are typing. Teammates on Windows also need an app that they can download from the repository.

**Goals**
- One calm background, modern rounded controls, a visible cursor and a highlighted field while typing.
- A searchable sidebar with groups that fold, instead of the old menu.
- The same app on Mac and Windows, built by GitHub and downloaded from Releases, without installing Python.

**Not in scope.** The services, their commands and the terminal mode (`python3 -m gui cli`) keep working as they do.

**Approaches**
1. *Qt for Python (chosen).* One app for both systems, in the language the team already uses. Larger download.
2. *Web page in a desktop window.* Free styling, but adds HTML, CSS and JavaScript to a Python project.
3. *SwiftUI on Mac and a second app on Windows.* SwiftUI does not run on Windows, so every screen is made twice.

**Design**
- `gui/theme.py`: colors, fonts, icons and the style sheet. `gui/widgets.py`: shared controls and results.
  `gui/gui.py`: the window. `sync_panel.py`: the Process Sync screen.
- Pages: sign-in, Home, one form for each service, Terminal, and screens added with `console.register_app`.
  `build(parent)` now returns a Qt widget. The window calls its `close()` when the session ends.
- Services still run one at a time on another thread, and late results never show on another page.
- `Console.describe` gives the titles, groups and choices that the CPU scheduler already offers to the interface.
- The downloaded app keeps accounts and files in the user's own data folder, because its program folder may be read-only.
- The builds are not signed with a paid certificate, so Mac and Windows show a warning the first time.
