"""API routers grouped by resource tag."""

import importlib.util
from pathlib import Path

from fastapi import APIRouter

_legacy_path = Path(__file__).resolve().parent.parent / "routes.py"
_spec = importlib.util.spec_from_file_location("backend.api._route_handlers", _legacy_path)
_legacy = importlib.util.module_from_spec(_spec)
assert _spec.loader is not None
_spec.loader.exec_module(_legacy)


def select_router(tag: str, names: tuple[str, ...]) -> APIRouter:
    router = APIRouter(tags=[tag])
    wanted = set(names)
    for route in _legacy.router.routes:
        endpoint = getattr(route, "endpoint", None)
        if endpoint is None or endpoint.__name__ not in wanted:
            continue
        router.add_api_route(
            route.path,
            endpoint,
            methods=list(route.methods or []),
            response_model=route.response_model,
            status_code=route.status_code,
            response_class=route.response_class,
            name=route.name,
        )
    return router


from .crawl import router as crawl_router
from .tasks import router as tasks_router
from .reports import router as reports_router
from .schedules import router as schedules_router
from .settings import router as settings_router
from .system import router as system_router
from .pages import router as pages_router

router = APIRouter()
for _router in (crawl_router, tasks_router, reports_router, schedules_router, settings_router, system_router, pages_router):
    router.include_router(_router)
