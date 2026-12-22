"""Loads every teammate's service into one console.

    python3 -m gui gui --services team_services
    python3 -m gui cli --services team_services

To add a part, write a module with register(console) and list it here.
"""
import file_management
import io_service
import security
import sync

SERVICES = [security, file_management, io_service, sync]


def register(console):
    for service in SERVICES:
        service.register(console)
