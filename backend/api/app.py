"""FastAPI application construction and process lifecycle."""

import asyncio
import logging
import os
import threading
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.base import BaseHTTPMiddleware

from backend.api.auth import configured_token, demo_mode_enabled, is_authenticated, same_origin_request
from backend.api.routes import router
from backend.paths import CHECKPOINTS_DIR, DATA_DIR, FRONTEND_DIR, OUTPUT_DIR
from backend.services.demo_seed import seed_demo_data

logger = logging.getLogger(__name__)


class WriteRateLimiter:
    def __init__(self, limit: int = 30, window_seconds: int = 60):
        self.limit = limit
        self.window_seconds = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, client_id: str) -> bool:
        now = time.monotonic()
        with self._lock:
            hits = self._hits[client_id]
            while hits and now - hits[0] >= self.window_seconds:
                hits.popleft()
            if len(hits) >= self.limit:
                return False
            hits.append(now)
            return True


try:
    _WRITE_RATE_LIMIT = max(1, int(os.getenv("WRITE_REQUESTS_PER_MINUTE", "30")))
except ValueError:
    _WRITE_RATE_LIMIT = 30
_write_rate_limiter = WriteRateLimiter(_WRITE_RATE_LIMIT)

try:
    _LOGIN_RATE_LIMIT = max(1, int(os.getenv("LOGIN_REQUESTS_PER_MINUTE", "10")))
except ValueError:
    _LOGIN_RATE_LIMIT = 10
_login_rate_limiter = WriteRateLimiter(_LOGIN_RATE_LIMIT)

PUBLIC_HEALTH_PATHS = {"/health", "/healthz", "/api/health", "/api/healthz"}

class SecurityMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        if path in PUBLIC_HEALTH_PATHS:
            return await call_next(request)
        token_configured = bool(configured_token())
        demo_mode = demo_mode_enabled()
        is_safe_method = request.method in {"GET", "HEAD", "OPTIONS"}
        is_login = path in {"/api/auth/login", "/login"}
        is_auth_status = path == "/api/auth/status"
        client_id = request.client.host if request.client else "unknown"
        if path == "/api/auth/login" and request.method == "POST":
            if not _login_rate_limiter.allow(client_id):
                return JSONResponse({"detail": "Too many login attempts"}, status_code=429)
        elif path.startswith("/api/") and request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            if not _write_rate_limiter.allow(client_id):
                return JSONResponse({"detail": "Write rate limit exceeded"}, status_code=429)
        if path.startswith("/api/") and not is_login and not is_auth_status:
            if (token_configured or demo_mode) and not (demo_mode and is_safe_method):
                if not is_authenticated(request):
                    detail = (
                        "Read-only demo mode — sign in to make changes."
                        if demo_mode
                        else "Authentication required"
                    )
                    return JSONResponse({"detail": detail}, status_code=401)
                if request.method in {"POST", "PUT", "PATCH", "DELETE"} and not request.headers.get("authorization") and not request.headers.get("x-requested-with") and not same_origin_request(request):
                    return JSONResponse({"detail": "CSRF protection rejected the request"}, status_code=403)
        if token_configured and not demo_mode and not is_login and path in {"/dashboard", "/crawls", "/reports", "/schedules", "/settings"} and not is_authenticated(request):
            return RedirectResponse("/login", status_code=307)
        response = await call_next(request)
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        response.headers.setdefault(
            "Content-Security-Policy-Report-Only",
            "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com; script-src 'self'; connect-src 'self'",
        )
        return response


@asynccontextmanager
async def lifespan(app: FastAPI):
    from backend.api import server
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    CHECKPOINTS_DIR.mkdir(parents=True, exist_ok=True)
    if demo_mode_enabled():
        try:
            seed_demo_data(server.task_manager, OUTPUT_DIR)
        except Exception:
            logger.exception("Demo seed failed at startup")
    settings = server.settings_manager._load_raw()
    server.task_manager.cleanup(retention_days=int(settings.get("task_retention_days", 30)), retention_max=int(settings.get("task_retention_max", 500)))
    server.scheduler.reset_for_startup(asyncio.get_running_loop())
    try:
        server.schedule_manager.reconcile_on_startup()
    except Exception:
        logger.exception("Schedule reconciliation failed at startup")
    scheduler_task = asyncio.create_task(server.scheduler.loop())
    try:
        yield
    finally:
        await server.scheduler.shutdown()
        try:
            await asyncio.wait_for(scheduler_task, timeout=10.0)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            scheduler_task.cancel()
        for task_id in server.worker_registry.active_ids():
            server.cancellation_registry.request(task_id)
        for task_id in server.worker_registry.active_ids():
            await server.worker_registry.cancel_and_wait(task_id, timeout=10.0)


def create_app() -> FastAPI:
    application = FastAPI(title="CrawlMaster API", lifespan=lifespan)
    application.add_middleware(SecurityMiddleware)
    origins = [x.strip() for x in os.getenv("CRAWLMASTER_CORS_ORIGINS", "").split(",") if x.strip()]
    if origins:
        application.add_middleware(CORSMiddleware, allow_origins=origins, allow_credentials=True, allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"], allow_headers=["Authorization", "Content-Type", "X-Requested-With"])
    FRONTEND_DIR.mkdir(exist_ok=True)
    OUTPUT_DIR.mkdir(exist_ok=True)
    application.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")
    application.include_router(router)

    @application.get("/healthz", tags=["system"])
    @application.get("/health", tags=["system"])
    async def health_check():
        return {"status": "ok"}

    return application


app = create_app()
