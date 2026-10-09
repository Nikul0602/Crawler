"""FastAPI dependency providers for the API service layer."""

from fastapi import Request


def _runtime():
    from backend.api import runtime
    return runtime


def get_task_manager():
    return _runtime().task_manager


def get_schedule_manager():
    return _runtime().schedule_manager


def get_settings_manager():
    return _runtime().settings_manager


def get_report_manager():
    return _runtime().report_manager


def get_request(request: Request) -> Request:
    return request
