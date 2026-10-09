"""Stable Uvicorn compatibility entry point."""

from backend.api.app import app
from backend.api.app import SecurityMiddleware, WriteRateLimiter, create_app, lifespan
from backend.api import runtime as _runtime


def __getattr__(name):
    """Expose legacy runtime names without keeping them in this shim."""
    return getattr(_runtime, name)
