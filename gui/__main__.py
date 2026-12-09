import argparse
import getpass
import importlib

from .core import Console


def terminal(console, title):
    print(f"{title}\nType help for services, gui to open the window, or exit to quit.")
    while True:
        try:
            line = input(f"{console.username or 'guest'}> ").strip()
            if line == "exit":
                return
            if line == "gui":
                from .gui import open_window
                open_window(console, title)
            else:
                print(console.line(line, lambda label: getpass.getpass(f"{label}: ")))
        except EOFError:
            return
        except KeyboardInterrupt:
            print("\nCancelled.")
        except Exception as error:
            print(f"Error: {error}")


def main():
    parser = argparse.ArgumentParser(description="Team OS simulator interface")
    parser.add_argument("view", choices=["cli", "gui"], default="gui", nargs="?")
    backends = parser.add_mutually_exclusive_group()
    backends.add_argument("--demo", action="store_true", help="use disposable demo accounts")
    backends.add_argument("--security", default="security", help="team security module")
    parser.add_argument("--services", action="append", default=[], metavar="MODULE",
                        help="module exporting register(console), repeatable")
    args = parser.parse_args()
    try:
        if args.demo:
            from .demo import DemoSecurity
            backend = DemoSecurity()
        else:
            backend = importlib.import_module(args.security)
        console = Console(backend)
        for module in args.services:
            importlib.import_module(module).register(console)
    except (ImportError, AttributeError, ValueError, TypeError) as error:
        parser.exit(2, f"Cannot load the OS services: {error}\nUse --demo for the standalone demonstration.\n")

    title = "OS Simulator" + (" (demo)" if args.demo else "")
    try:
        if args.view == "cli":
            terminal(console, title)
        else:
            from .gui import open_window
            open_window(console, title)
    finally:
        if console.session_id is not None:
            try:
                console.invoke("logout", {})
            except Exception as error:
                parser.exit(1, f"Could not end the session: {error}\n")


if __name__ == "__main__":
    main()
