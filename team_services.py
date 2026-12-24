"""Loads every teammate's service into one console.

    python3 -m gui gui --services team_services
    python3 -m gui cli --services team_services

To add a part, write a module with register(console) and list it here. A file that
is not in the folder yet is skipped, so the system starts while a part is missing.
"""
import importlib

# The scheduler comes right after security, because the parts below give it their steps and apps.
NAMES = ["security", "cpu_scheduling_ipc", "memory_management", "file_management", "io_service", "process_sync_ai", "sync"]


def load(names):
    services = []
    for name in names:
        try:
            services.append(importlib.import_module(name))
        except ModuleNotFoundError as error:
            if error.name != name:          # the file is there, but something that it needs is not
                raise
            print(f"Not loaded yet: {name}.py is not in the folder.")
    return services


SERVICES = load(NAMES)


def register(console):
    for service in SERVICES:
        service.register(console)
