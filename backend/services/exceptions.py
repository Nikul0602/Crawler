"""Service-layer domain errors.

Managers raise these; only the API layer converts them to HTTP responses
(404 / 409). This keeps the storage/service layer independent of FastAPI.
"""


class ScheduleNotFoundError(Exception):
    """The requested schedule does not exist."""


class ScheduleConflictError(Exception):
    """The schedule cannot be claimed right now (paused, not due, already
    dispatched, or an active run already exists)."""
