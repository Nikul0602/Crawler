import sys
import asyncio
import logging
import os
import re
import threading
import shutil
import uuid
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional, Literal

from fastapi import FastAPI, BackgroundTasks, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import BaseHTTPMiddleware
from fastapi.responses import HTMLResponse, StreamingResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator

# Fix for Playwright/asyncio NotImplementedError on Windows
if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

from backend.services.task_manager import task_manager
from backend.services.settings_manager import settings_manager
from backend.services.schedule_manager import schedule_manager
from backend.services.report_manager import report_manager
from backend.services.worker_registry import (
    cancellation_registry,
    worker_registry,
)
from backend.core.config import PipelineConfig, CrawlerConfig
from backend.core.defaults import DEFAULTS, LIMITS
from backend.crawler.orchestrator import CrawlOrchestrator
from backend.exporters.markdown_report import generate_markdown_report
from backend.exporters.json_export import export_json
from backend.paths import FRONTEND_DIR, OUTPUT_DIR, DATA_DIR, CHECKPOINT_FILE, CHECKPOINTS_DIR
from backend.discovery.url_utils import extract_base_domain, normalize_url
from backend.services.url_validator import validate_crawl_url
from backend.services.claim_lock import global_claim_lock
from backend.services.exceptions import ScheduleConflictError, ScheduleNotFoundError
from backend.api.auth import SESSION_COOKIE, configured_token, is_authenticated, same_origin_request

logger = logging.getLogger(__name__)


# ── Indian Standard Time helpers ──────────────────────────────────────────────

try:
    from zoneinfo import ZoneInfo
    IST = ZoneInfo("Asia/Kolkata")
except Exception:  # tzdata missing (common on Windows): IST has no DST
    IST = timezone(timedelta(hours=5, minutes=30), "IST")

RUN_AT_LOCAL_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$")


def validate_run_at_local(local_str: str, tz: str = "Asia/Kolkata") -> str:
    """Convert a naive IST ``YYYY-MM-DDTHH:MM`` value to a UTC ISO timestamp.

    Rejects other timezones, any tz suffix (Z / +HH:MM / -HH:MM), seconds,
    and times that are not in the future.
    """
    if tz != "Asia/Kolkata":
        raise HTTPException(status_code=400, detail="Only Asia/Kolkata timezone is allowed")
    if not isinstance(local_str, str) or not RUN_AT_LOCAL_RE.match(local_str):
        raise HTTPException(
            status_code=400,
            detail="run_at_local must be naive YYYY-MM-DDTHH:MM without timezone suffix",
        )
    try:
        naive = datetime.fromisoformat(local_str)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date/time; expected YYYY-MM-DDTHH:MM")
    if naive.tzinfo is not None:
        raise HTTPException(status_code=400, detail="run_at_local must not contain timezone info")
    utc = naive.replace(tzinfo=IST).astimezone(timezone.utc)
    if utc <= datetime.now(timezone.utc):
        raise HTTPException(status_code=400, detail="Run time must be in the future (IST)")
    return utc.isoformat()


def build_crawl_request(schedule: dict) -> "CrawlRequest":
    """Build the existing CrawlRequest from a persisted schedule config.

    Validates the URL and clamps values to the same bounds as manual crawls.
    Raises ValueError for an invalid URL.
    """
    url = validate_crawl_url(schedule.get("url", ""))
    cfg = schedule.get("config") or {}

    def _clamp(value, default, lo, hi, cast):
        try:
            return max(lo, min(cast(value if value is not None else default), hi))
        except (TypeError, ValueError):
            return default

    return CrawlRequest(
        url=url,
        max_pages=_clamp(cfg.get("max_pages"), DEFAULTS.max_pages, *LIMITS["max_pages"], int),
        max_depth=_clamp(cfg.get("max_depth"), DEFAULTS.max_depth, *LIMITS["max_depth"], int),
        max_time=_clamp(cfg.get("max_time"), DEFAULTS.max_time, *LIMITS["max_time"], int),
        delay=_clamp(cfg.get("delay"), DEFAULTS.delay, *LIMITS["delay"], float),
        concurrent=_clamp(cfg.get("concurrent"), DEFAULTS.concurrent, *LIMITS["concurrent"], int),
        max_discovered_urls=_clamp(cfg.get("max_discovered_urls"), DEFAULTS.max_discovered_urls, *LIMITS["max_discovered_urls"], int),
        timeout=_clamp(cfg.get("timeout"), DEFAULTS.timeout, *LIMITS["timeout"], int),
        cancellation_grace_seconds=_clamp(cfg.get("cancellation_grace_seconds"), DEFAULTS.cancellation_grace_seconds, *LIMITS["cancellation_grace_seconds"], int),
        no_robots=bool(cfg.get("no_robots", False)),
    )


def _task_config_from_request(req: "CrawlRequest") -> dict:
    return {
        "max_pages": req.max_pages,
        "max_depth": req.max_depth,
        "max_time": req.max_time,
        "delay": req.delay,
        "concurrent": req.concurrent,
        "max_discovered_urls": req.max_discovered_urls,
        "timeout": req.timeout,
        "cancellation_grace_seconds": req.cancellation_grace_seconds,
        "no_robots": req.no_robots,
    }


def _start_schedule_worker(task_id: str, req: "CrawlRequest") -> None:
    """Start a crawl worker. MUST be called on the event-loop thread."""
    cancellation_registry.register(task_id)
    worker = asyncio.create_task(_run_crawl_worker(task_id, req))
    worker_registry.add(task_id, worker)
    worker.add_done_callback(lambda _, tid=task_id: worker_registry.remove(tid))


# ── Scheduler (event-driven, single process) ──────────────────────────────────

class Scheduler:
    """Sleeps until the earliest due schedule, waking early on change/stop.

    - ``_dispatch_due()`` runs in a worker thread under ``global_claim_lock``
      and only returns dispatch records; it never creates asyncio tasks.
    - ``_start_worker_on_main_loop()`` starts crawl workers on the event loop.
    - ``notify_change()`` is thread-safe (``call_soon_threadsafe``).
    """

    MAX_SLEEP_SECONDS = 60.0
    RETRY_SECONDS = 5.0

    def __init__(self):
        self._wake_event: Optional[asyncio.Event] = None
        self._stop_event: Optional[asyncio.Event] = None
        self._main_loop: Optional[asyncio.AbstractEventLoop] = None
        self._last_cleanup = 0.0

    def reset_for_startup(self, loop: asyncio.AbstractEventLoop) -> None:
        """Create fresh asyncio events when the FastAPI lifespan starts."""
        self._wake_event = asyncio.Event()
        self._stop_event = asyncio.Event()
        self._main_loop = loop

    async def loop(self) -> None:
        while not self._stop_event.is_set():
            now = time.monotonic()
            if now - self._last_cleanup >= 86400:
                settings = settings_manager._load_raw()
                task_manager.cleanup(
                    retention_days=int(settings.get("task_retention_days", 30)),
                    retention_max=int(settings.get("task_retention_max", 500)),
                )
                self._last_cleanup = now
            # Consume a previous wake before taking the next snapshot.  A
            # schedule change that happens while get_next_due_at() is running
            # remains visible to the following wait instead of being cleared
            # after the wait and lost.
            self._wake_event.clear()
            try:
                next_due = await asyncio.to_thread(schedule_manager.get_next_due_at)
            except Exception:
                logger.exception("Scheduler failed to read schedules")
                next_due = None

            if next_due is None:
                await self._wait_for_wake_or_stop(self.MAX_SLEEP_SECONDS)
                continue

            delay = (next_due - datetime.now(timezone.utc)).total_seconds()
            if delay > 0:
                # Capped so wall-clock changes are picked up; re-evaluate after.
                await self._wait_for_wake_or_stop(min(delay, self.MAX_SLEEP_SECONDS))
                continue

            try:
                dispatches = await asyncio.to_thread(self._dispatch_due)
            except Exception:
                logger.exception("Scheduler dispatch failed")
                dispatches = []
            for dispatch in dispatches:
                self._start_worker_on_main_loop(dispatch)
            if not dispatches:
                # Due but not claimable (e.g. an active manual run): back off
                # instead of spinning.
                await self._wait_for_wake_or_stop(self.RETRY_SECONDS)

    async def _wait_for_wake_or_stop(self, timeout: float) -> None:
        """Wait without blocking the event loop or leaking pending tasks."""
        wake_task = asyncio.create_task(self._wake_event.wait())
        stop_task = asyncio.create_task(self._stop_event.wait())
        try:
            await asyncio.wait(
                {wake_task, stop_task},
                timeout=max(0.0, timeout),
                return_when=asyncio.FIRST_COMPLETED,
            )
        finally:
            for pending in (wake_task, stop_task):
                if not pending.done():
                    pending.cancel()
            await asyncio.gather(wake_task, stop_task, return_exceptions=True)

    def _dispatch_due(self) -> list[dict]:
        """Claim due schedules and create their tasks (worker thread)."""
        dispatches: list[dict] = []
        with global_claim_lock:
            for schedule in schedule_manager.get_due_schedules():
                sid = schedule["id"]
                task_id = str(uuid.uuid4())
                try:
                    # Claim first, then build the request from the claimed
                    # record.  The initial due-schedule snapshot may be stale
                    # if the user edits the schedule concurrently.
                    claimed, previous = schedule_manager.atomic_claim(sid, task_id, is_manual=False)
                except (ScheduleConflictError, ScheduleNotFoundError):
                    continue
                try:
                    req = build_crawl_request(claimed)
                    task_manager.create_task(
                        url=req.url,
                        request_config=_task_config_from_request(req),
                        schedule_id=sid,
                        target_domain=extract_base_domain(normalize_url(req.url)),
                        task_id=task_id,
                    )
                except ValueError:
                    # Consume the automatic run so an invalid URL cannot cause
                    # a dispatch loop; the schedule itself is retained.
                    schedule_manager.rollback_claim(sid, previous)
                    try:
                        schedule_manager.update_fields(sid, {
                            "last_run_status": "Invalid URL",
                            "next_run_at": None,
                            "automatic_dispatched": True,
                        })
                    except ScheduleNotFoundError:
                        pass
                    continue
                except Exception:
                    logger.exception("Failed to create task for schedule %s", sid)
                    schedule_manager.rollback_claim(sid, previous)
                    continue
                dispatches.append({"task_id": task_id, "schedule": claimed, "request": req})
        return dispatches

    def _start_worker_on_main_loop(self, dispatch: dict) -> None:
        """Create the async crawl worker on the scheduler event-loop thread."""
        _start_schedule_worker(dispatch["task_id"], dispatch["request"])

    def notify_change(self) -> None:
        loop, wake = self._main_loop, self._wake_event
        if loop is None or wake is None or loop.is_closed():
            return
        try:
            loop.call_soon_threadsafe(wake.set)
        except RuntimeError:
            pass  # loop shutting down

    async def shutdown(self) -> None:
        if self._stop_event is not None:
            self._stop_event.set()
        if self._wake_event is not None:
            self._wake_event.set()


scheduler = Scheduler()
try:
    MAX_ACTIVE_CRAWLS = max(1, int(os.getenv("MAX_ACTIVE_CRAWLS", "2")))
except ValueError:
    MAX_ACTIVE_CRAWLS = 2
MAX_QUEUED_CRAWLS = 50
crawl_semaphore = asyncio.Semaphore(MAX_ACTIVE_CRAWLS)


# ── Lifespan (startup / shutdown + scheduler loop) ────────────────────────────

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup: ensure directories exist
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    CHECKPOINTS_DIR.mkdir(parents=True, exist_ok=True)
    settings = settings_manager._load_raw()
    task_manager.cleanup(
        retention_days=int(settings.get("task_retention_days", 30)),
        retention_max=int(settings.get("task_retention_max", 500)),
    )

    loop = asyncio.get_running_loop()
    scheduler.reset_for_startup(loop)
    try:
        schedule_manager.reconcile_on_startup()
    except Exception:
        logger.exception("Schedule reconciliation failed at startup")
    scheduler_task = asyncio.create_task(scheduler.loop())

    try:
        yield  # ── application runs here ──
    finally:
        # Shutdown: stop the scheduler promptly and wait for its loop to exit.
        await scheduler.shutdown()
        try:
            await asyncio.wait_for(scheduler_task, timeout=10.0)
        except (asyncio.TimeoutError, asyncio.CancelledError):
            scheduler_task.cancel()
        except Exception:
            logger.exception("Scheduler loop exited with an error")
        # Request cancellation and wait briefly for all active workers to finish.
        for task_id in worker_registry.active_ids():
            cancellation_registry.request(task_id)
        for task_id in worker_registry.active_ids():
            await worker_registry.cancel_and_wait(task_id, timeout=10.0)


# ── Application ───────────────────────────────────────────────────────────────

app = FastAPI(title="CrawlMaster API", lifespan=lifespan)


class SecurityMiddleware(BaseHTTPMiddleware):
    """Apply authentication, CSRF checks, and browser security headers."""

    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        token_configured = bool(configured_token())
        is_login = path == "/api/auth/login" or path == "/login"

        if (
            path.startswith("/api/")
            and path != "/api/auth/login"
            and request.method in {"POST", "PUT", "PATCH", "DELETE"}
        ):
            client_id = request.client.host if request.client else "unknown"
            if not _write_rate_limiter.allow(client_id):
                return JSONResponse({"detail": "Write rate limit exceeded"}, status_code=429)

        if token_configured and not is_login and path.startswith("/api/"):
            if not is_authenticated(request):
                return JSONResponse({"detail": "Authentication required"}, status_code=401)
            if (
                request.method in {"POST", "PUT", "PATCH", "DELETE"}
                and not request.headers.get("authorization")
                and not request.headers.get("x-requested-with")
                and not same_origin_request(request)
            ):
                return JSONResponse({"detail": "CSRF protection rejected the request"}, status_code=403)

        if token_configured and not is_login and path in {"/", "/crawls", "/reports", "/schedules", "/settings"}:
            if not is_authenticated(request):
                return RedirectResponse("/login", status_code=307)

        response = await call_next(request)
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "same-origin")
        response.headers.setdefault(
            "Content-Security-Policy-Report-Only",
            "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
            "script-src 'self'; connect-src 'self'",
        )
        return response


class WriteRateLimiter:
    """Process-local per-client limiter for state-changing API requests."""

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


app.add_middleware(SecurityMiddleware)
cors_origins = [
    origin.strip()
    for origin in os.getenv("CRAWLMASTER_CORS_ORIGINS", "").split(",")
    if origin.strip()
]
if cors_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Requested-With"],
    )

# Ensure static files directory exists (may run before lifespan on some setups)
FRONTEND_DIR.mkdir(exist_ok=True)
OUTPUT_DIR.mkdir(exist_ok=True)

# Mount static files (HTML, CSS, JS, assets)
app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")

_report_locks: dict[str, threading.Lock] = {}
_report_locks_guard = threading.Lock()


def _report_lock(domain: str) -> threading.Lock:
    with _report_locks_guard:
        return _report_locks.setdefault(domain, threading.Lock())


# ── Request / response models ─────────────────────────────────────────────────

class CrawlRequest(BaseModel):
    url: str
    max_pages: Optional[int] = Field(default=None, ge=LIMITS["max_pages"][0], le=LIMITS["max_pages"][1])
    max_depth: Optional[int] = Field(default=None, ge=LIMITS["max_depth"][0], le=LIMITS["max_depth"][1])
    max_time: Optional[int] = Field(default=None, ge=LIMITS["max_time"][0], le=LIMITS["max_time"][1])
    delay: Optional[float] = Field(default=None, ge=LIMITS["delay"][0], le=LIMITS["delay"][1])
    concurrent: Optional[int] = Field(default=None, ge=LIMITS["concurrent"][0], le=LIMITS["concurrent"][1])
    max_discovered_urls: Optional[int] = Field(default=None, ge=LIMITS["max_discovered_urls"][0], le=LIMITS["max_discovered_urls"][1])
    timeout: Optional[int] = Field(default=None, ge=LIMITS["timeout"][0], le=LIMITS["timeout"][1])
    cancellation_grace_seconds: Optional[int] = Field(default=None, ge=LIMITS["cancellation_grace_seconds"][0], le=LIMITS["cancellation_grace_seconds"][1])
    no_robots: Optional[bool] = None


def _check_run_at_local_format(v: str) -> str:
    if "Z" in v or "z" in v or "+" in v[10:] or "-" in v[10:]:
        raise ValueError("run_at_local must not include a timezone suffix")
    if not RUN_AT_LOCAL_RE.match(v):
        raise ValueError("run_at_local must be YYYY-MM-DDTHH:MM")
    return v


class ScheduleCreateRequest(BaseModel):
    """One-time schedule. ``run_at_local`` is a naive IST wall-clock value."""
    name: str = ""
    url: str
    run_at_local: str  # YYYY-MM-DDTHH:MM in Asia/Kolkata
    timezone: Literal["Asia/Kolkata"] = "Asia/Kolkata"
    request_config: dict = Field(default_factory=dict)

    @field_validator("run_at_local")
    @classmethod
    def check_format(cls, v: str) -> str:
        return _check_run_at_local_format(v)


class ScheduleUpdateRequest(BaseModel):
    """Partial update; only supplied fields change."""
    name: Optional[str] = None
    url: Optional[str] = None
    run_at_local: Optional[str] = None
    timezone: Literal["Asia/Kolkata"] = "Asia/Kolkata"
    request_config: Optional[dict] = None

    @field_validator("run_at_local")
    @classmethod
    def check_format(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        return _check_run_at_local_format(v)


class SettingsUpdateRequest(BaseModel):
    max_pages: Optional[int] = Field(default=None, ge=1, le=5000)
    max_depth: Optional[int] = Field(default=None, ge=1, le=20)
    concurrent: Optional[int] = Field(default=None, ge=1, le=20)
    delay: Optional[float] = Field(default=None, ge=0.0, le=60.0)
    max_time: Optional[int] = Field(default=None, ge=1, le=1440)
    max_discovered_urls: Optional[int] = Field(default=None, ge=LIMITS["max_discovered_urls"][0], le=LIMITS["max_discovered_urls"][1])
    timeout: Optional[int] = Field(default=None, ge=LIMITS["timeout"][0], le=LIMITS["timeout"][1])
    cancellation_grace_seconds: Optional[int] = Field(default=None, ge=LIMITS["cancellation_grace_seconds"][0], le=LIMITS["cancellation_grace_seconds"][1])
    respect_robots: Optional[bool] = None
    enable_crawl4ai: Optional[bool] = None
    enable_scrapling: Optional[bool] = None
    enable_jina: Optional[bool] = None
    enable_curl_tls: Optional[bool] = None
    enable_curl_rotated: Optional[bool] = None
    enable_httpx: Optional[bool] = None
    jina_api_key: Optional[str] = None
    theme: Optional[Literal["light", "dark", "system"]] = None
    polling_interval: Optional[Literal[0, 2, 5, 10]] = None
    task_retention_days: Optional[int] = Field(default=None, ge=1, le=3650)
    task_retention_max: Optional[int] = Field(default=None, ge=1, le=100000)


class LoginRequest(BaseModel):
    token: str


# ── Crawl background task ─────────────────────────────────────────────────────

def background_crawl_task(task_id: str, req: CrawlRequest):
    """Sync wrapper — runs the async crawl in a fresh event loop on a worker thread."""
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
    asyncio.run(_async_crawl_task(task_id, req))


def _finalize_task(task_id: str, status: str, **fields) -> None:
    """Persist one terminal outcome and synchronize any linked schedule."""
    with global_claim_lock:
        task_manager.update_task(task_id, status=status, **fields)
        task = task_manager.get_task(task_id) or {}
        schedule_id = task.get("schedule_id")
        if schedule_id:
            schedule_status = {
                "Completed": "Completed",
                "Failed": "Failed",
                "Cancelled": "Cancelled",
                "CancellationTimedOut": "CancellationTimedOut",
            }.get(status)
            if schedule_status:
                schedule_manager.update_last_run_status(
                    schedule_id, schedule_status, task_id=task_id
                )
    if schedule_id:
        scheduler.notify_change()


async def _run_crawl_worker(task_id: str, req: CrawlRequest):
    """Run a blocking-thread crawl and keep it visible to cancellation/shutdown."""
    worker = asyncio.current_task()
    if worker is not None and worker_registry.get(task_id) is None:
        worker_registry.add(task_id, worker)
    try:
        async with crawl_semaphore:
            await asyncio.to_thread(background_crawl_task, task_id, req)
    finally:
        event = cancellation_registry.get(task_id)
        task = task_manager.get_task(task_id) or {}
        if (event is not None and event.is_set()) or task.get("status") == "CancellationRequested":
            _finalize_task(
                task_id,
                status="Cancelled",
                cancelled_at=datetime.now().isoformat(),
                completed_at=datetime.now().isoformat(),
                error=None,
            )
        cancellation_registry.remove(task_id)
        worker_registry.remove(task_id)


async def _async_crawl_task(task_id: str, req: CrawlRequest):
    cancel_event = cancellation_registry.get(task_id)
    try:
        if cancel_event is not None and cancel_event.is_set():
            return
        task_manager.update_task(task_id, status="Running")

        stored = task_manager.get_task(task_id) or {}
        effective = stored.get("request_config") or {}
        max_pages = effective.get("max_pages", DEFAULTS.max_pages)
        max_depth = effective.get("max_depth", DEFAULTS.max_depth)
        max_time = effective.get("max_time", DEFAULTS.max_time)
        max_discovered_urls = effective.get("max_discovered_urls", DEFAULTS.max_discovered_urls)
        cancellation_grace_seconds = effective.get(
            "cancellation_grace_seconds", DEFAULTS.cancellation_grace_seconds
        )
        delay = effective.get("delay", DEFAULTS.delay)
        concurrent = effective.get("concurrent", DEFAULTS.concurrent)
        no_robots = effective.get("no_robots", False)
        saved = settings_manager.get_effective_pipeline_config()
        pipeline_config = PipelineConfig(
            timeout=effective.get("timeout", saved.get("timeout", DEFAULTS.timeout)),
            enable_crawl4ai=saved.get("enable_crawl4ai", True),
            enable_scrapling=saved.get("enable_scrapling", True),
            enable_jina=saved.get("enable_jina", False),
            enable_curl_tls=saved.get("enable_curl_tls", True),
            enable_curl_rotated=saved.get("enable_curl_rotated", True),
            enable_httpx=saved.get("enable_httpx", True),
            jina_api_key=saved.get("jina_api_key", ""),
            max_response_bytes=DEFAULTS.max_response_bytes,
            cancellation_event=cancel_event,
        )

        crawler_config = CrawlerConfig(
            max_pages=max_pages,
            max_discovered_urls=max_discovered_urls,
            max_depth=max_depth,
            max_time_minutes=max_time,
            request_delay=delay,
            max_concurrent=concurrent,
            cancellation_grace_seconds=cancellation_grace_seconds,
            respect_robots=not no_robots,
            pipeline=pipeline_config,
        )

        crawler_config.checkpoint_file = str(CHECKPOINTS_DIR / f"{task_id}.json")
        orchestrator = CrawlOrchestrator(
            config=crawler_config, pipeline_config=pipeline_config
        )

        start_time = datetime.now()

        def progress_callback(completed, total, current_url):
            progress_pct = int((completed / total) * 100) if total > 0 else 0
            task_manager.update_task(
                task_id, progress=progress_pct, pages_crawled=completed
            )

        report = await orchestrator.crawl(
            url=req.url,
            resume=False,
            progress_callback=progress_callback,
            cancellation_event=cancel_event,
        )

        if cancel_event is not None and cancel_event.is_set():
            return

        # Publish a complete report from a task-specific temporary directory.
        tmp_dir = OUTPUT_DIR / f"_tmp_{task_id}"
        backup_dir = OUTPUT_DIR / f"_old_{task_id}"
        final_dir = OUTPUT_DIR / report.domain
        if tmp_dir.exists():
            shutil.rmtree(tmp_dir)
        if backup_dir.exists():
            shutil.rmtree(backup_dir)
        tmp_dir.mkdir(parents=True, exist_ok=True)
        try:
            json_path = export_json(report, tmp_dir)
            generate_markdown_report(report, tmp_dir)
            report_manager.generate_summary_json(report.domain, json_path, report=report)
            if cancel_event is not None and cancel_event.is_set():
                shutil.rmtree(tmp_dir, ignore_errors=True)
                return
            # Keep the previous report recoverable until promotion succeeds.
            with _report_lock(report.domain):
                if final_dir.exists():
                    final_dir.rename(backup_dir)
                try:
                    tmp_dir.rename(final_dir)
                except Exception:
                    if backup_dir.exists() and not final_dir.exists():
                        backup_dir.rename(final_dir)
                    raise
                if backup_dir.exists():
                    shutil.rmtree(backup_dir)
        except Exception:
            if tmp_dir.exists():
                shutil.rmtree(tmp_dir, ignore_errors=True)
            raise

        end_time = datetime.now()
        duration_secs = int((end_time - start_time).total_seconds())
        mins, secs = divmod(duration_secs, 60)
        duration_str = f"{mins:02d}:{secs:02d}"

        _finalize_task(
            task_id,
            status="Completed",
            progress=100,
            pages_crawled=report.total_pages_crawled,
            completed_at=end_time.isoformat(),
            duration=duration_str,
            report_domain=report.domain,
        )

    except Exception as e:
        if cancel_event is not None and cancel_event.is_set():
            return
        _finalize_task(
            task_id,
            status="Failed",
            error=str(e),
            completed_at=datetime.now().isoformat(),
        )


# ══════════════════════════════════════════════════════════════════════════════
# API Routes
# ══════════════════════════════════════════════════════════════════════════════

# ── Crawl ─────────────────────────────────────────────────────────────────────

@app.post("/api/auth/login")
def login(req: LoginRequest):
    expected = configured_token()
    if not expected:
        return {"authenticated": True, "auth_required": False}
    import hmac
    if not hmac.compare_digest(req.token, expected):
        raise HTTPException(status_code=401, detail="Invalid token")
    response = JSONResponse({"authenticated": True, "auth_required": True})
    response.set_cookie(
        SESSION_COOKIE,
        expected,
        httponly=True,
        samesite="strict",
        secure=os.getenv("CRAWLMASTER_COOKIE_SECURE", "0").lower() in {"1", "true", "yes"},
    )
    return response

@app.post("/api/crawl")
async def start_crawl(req: CrawlRequest, background_tasks: BackgroundTasks):
    queued = sum(
        1 for task in task_manager.get_all_tasks() if task.get("status") == "Queued"
    )
    if queued >= MAX_QUEUED_CRAWLS:
        raise HTTPException(status_code=429, detail="Crawl queue is full")
    try:
        req.url = validate_crawl_url(req.url)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    defaults = settings_manager.get_effective_crawler_config()
    request_config = {
        "max_pages": req.max_pages if req.max_pages is not None else defaults["max_pages"],
        "max_depth": req.max_depth if req.max_depth is not None else defaults["max_depth"],
        "max_time": req.max_time if req.max_time is not None else defaults["max_time"],
        "delay": req.delay if req.delay is not None else defaults["delay"],
        "concurrent": req.concurrent if req.concurrent is not None else defaults["concurrent"],
        "max_discovered_urls": req.max_discovered_urls if req.max_discovered_urls is not None else defaults["max_discovered_urls"],
        "timeout": req.timeout if req.timeout is not None else defaults["timeout"],
        "cancellation_grace_seconds": req.cancellation_grace_seconds if req.cancellation_grace_seconds is not None else defaults["cancellation_grace_seconds"],
        "no_robots": req.no_robots if req.no_robots is not None else defaults["no_robots"],
    }
    req = CrawlRequest(url=req.url, **request_config)
    target_domain = extract_base_domain(normalize_url(req.url))
    task_id = task_manager.create_task(
        req.url, request_config=request_config, target_domain=target_domain
    )
    cancellation_registry.register(task_id)
    background_tasks.add_task(_run_crawl_worker, task_id, req)
    return {"task_id": task_id, "message": "Crawling started"}


# ── Tasks ─────────────────────────────────────────────────────────────────────

@app.get("/api/tasks")
def get_all_tasks(limit: Optional[int] = Query(default=None, ge=1, le=1000)):
    """All tasks, enriched with the state of their owning schedule.

    schedule_state: "manual" | "active" | "paused" | "orphaned"
    The Crawls page hides tasks whose schedule is paused.
    """
    with global_claim_lock:
        tasks = task_manager.get_all_tasks()  # copies
        sched_dict = schedule_manager.get_all_dict()
    for t in tasks:
        sid = t.get("schedule_id")
        if not sid:
            t["schedule_state"] = "manual"
            t["schedule_enabled"] = None
            t["schedule_exists"] = False
        elif sid not in sched_dict:
            t["schedule_state"] = "orphaned"
            t["schedule_enabled"] = None
            t["schedule_exists"] = False
        else:
            enabled = bool(sched_dict[sid].get("enabled", True))
            t["schedule_state"] = "active" if enabled else "paused"
            t["schedule_enabled"] = enabled
            t["schedule_exists"] = True
    return tasks if limit is None else tasks[:limit]


@app.post("/api/tasks/cleanup")
def cleanup_tasks():
    settings = settings_manager._load_raw()
    removed = task_manager.cleanup(
        retention_days=int(settings.get("task_retention_days", 30)),
        retention_max=int(settings.get("task_retention_max", 500)),
    )
    return {"success": True, "removed": removed}


@app.get("/api/tasks/{task_id}")
def get_task(task_id: str):
    task = task_manager.get_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    return task


@app.get("/api/status/{task_id}")
def get_status(task_id: str):
    task = task_manager.get_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    return task


@app.post("/api/tasks/{task_id}/cancel", status_code=202)
def cancel_task(task_id: str):
    task = task_manager.get_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    if task.get("status") in {"Completed", "Failed", "Cancelled"}:
        raise HTTPException(status_code=409, detail="Task is no longer active")
    task_manager.update_task(task_id, status="CancellationRequested")
    if not cancellation_registry.request(task_id):
        cancellation_registry.register(task_id).set()
    return {"task_id": task_id, "status": "CancellationRequested"}


@app.post("/api/tasks/{task_id}/rerun")
async def rerun_task(task_id: str, background_tasks: BackgroundTasks):
    original = task_manager.get_task(task_id)
    if not original:
        raise HTTPException(status_code=404, detail="Task not found")

    try:
        url = validate_crawl_url(original["url"])
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    cfg = task_manager.rerun_task(task_id)
    cfg = cfg or {}
    req = CrawlRequest(
        url=url,
        max_pages=cfg.get("max_pages", DEFAULTS.max_pages),
        max_depth=cfg.get("max_depth", DEFAULTS.max_depth),
        max_time=cfg.get("max_time", DEFAULTS.max_time),
        delay=cfg.get("delay", DEFAULTS.delay),
        concurrent=cfg.get("concurrent", DEFAULTS.concurrent),
        max_discovered_urls=cfg.get("max_discovered_urls", DEFAULTS.max_discovered_urls),
        timeout=cfg.get("timeout", DEFAULTS.timeout),
        cancellation_grace_seconds=cfg.get("cancellation_grace_seconds", DEFAULTS.cancellation_grace_seconds),
        no_robots=cfg.get("no_robots", False),
    )
    target_domain = extract_base_domain(normalize_url(url))
    new_task_id = task_manager.create_task(
        url, request_config=cfg, target_domain=target_domain
    )
    cancellation_registry.register(new_task_id)
    background_tasks.add_task(_run_crawl_worker, new_task_id, req)
    return {"task_id": new_task_id, "message": "Re-run started"}


@app.delete("/api/tasks/{task_id}")
def delete_task(task_id: str):
    task = task_manager.get_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    if task.get("status") in {"Running", "CancellationRequested"}:
        raise HTTPException(status_code=409, detail="Cannot delete an active task")
    deleted = task_manager.delete_task(task_id)
    return {"success": deleted}


# ── Reports ───────────────────────────────────────────────────────────────────

@app.get("/api/reports")
def list_reports():
    return report_manager.get_all_summaries()


@app.get("/api/reports/{domain}")
def get_report(domain: str):
    detail = report_manager.get_report_detail(domain)
    if detail is None:
        raise HTTPException(status_code=404, detail="Report not found")
    return detail


@app.get("/api/reports/{domain}/pages")
def get_report_pages(
    domain: str,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=25, ge=1, le=100),
    query: str = Query(default=""),
):
    result = report_manager.get_pages(domain, offset=offset, limit=limit, query=query)
    if result is None:
        raise HTTPException(status_code=404, detail="Report not found")
    return result


@app.get("/api/reports/{domain}/download")
def download_report(domain: str, format: str = Query(default="json")):
    report_dir_candidate = report_manager.get_report_dir(domain)
    if report_dir_candidate is None:
        raise HTTPException(status_code=404, detail="Report not found")

    if format not in {"markdown", "json", "csv"}:
        raise HTTPException(status_code=422, detail="Unsupported report format")

    if format == "markdown":
        md_file = report_dir_candidate / "report.md"
        if not md_file.exists():
            raise HTTPException(status_code=404, detail="Markdown report not found")
        return StreamingResponse(
            open(md_file, "rb"),
            media_type="text/markdown",
            headers={"Content-Disposition": f'attachment; filename="{domain}_report.md"'},
        )
    elif format == "csv":
        generator = report_manager.stream_csv(domain)
        if generator is None:
            raise HTTPException(status_code=404, detail="Report not found")
        return StreamingResponse(
            generator,
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="{domain}_pages.csv"'},
        )
    else:  # json (default)
        json_file = report_dir_candidate / "data.json"
        if not json_file.exists():
            raise HTTPException(status_code=404, detail="JSON report not found")
        return StreamingResponse(
            open(json_file, "rb"),
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="{domain}_data.json"'},
        )


@app.delete("/api/reports/{domain}")
def delete_report(domain: str):
    active_domains = task_manager.get_active_domains()
    if domain in active_domains:
        raise HTTPException(
            status_code=409, detail="Cannot delete report while crawl is active"
        )
    with _report_lock(domain):
        deleted = report_manager.delete_report(domain, active_domains)
    if not deleted:
        raise HTTPException(status_code=404, detail="Report not found or invalid domain")
    return {"success": True}


# ── Schedules ─────────────────────────────────────────────────────────────────

@app.get("/api/schedules")
def list_schedules():
    """All schedules, each with ``has_active_run`` (Queued/Running/
    CancellationRequested task exists), independent of enabled state."""
    with global_claim_lock:
        schedules = schedule_manager.get_all()  # freshly loaded dicts
        active_ids = task_manager.get_active_schedule_ids()
    for s in schedules:
        s["has_active_run"] = s.get("id") in active_ids
    return schedules


@app.post("/api/schedules")
def create_schedule(req: ScheduleCreateRequest):
    if not req.url:
        raise HTTPException(status_code=422, detail="URL is required")
    try:
        url = validate_crawl_url(req.url)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    run_at_utc = validate_run_at_local(req.run_at_local, req.timezone)
    try:
        result = schedule_manager.create({
            "name": req.name,
            "url": url,
            "run_at": run_at_utc,
            "timezone": "Asia/Kolkata",
            "config": req.request_config or {},
        })
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    scheduler.notify_change()
    return result


@app.put("/api/schedules/{sched_id}")
def update_schedule(sched_id: str, req: ScheduleUpdateRequest):
    payload: dict = {}
    try:
        if req.name is not None:
            payload["name"] = req.name
        if req.url:
            payload["url"] = validate_crawl_url(req.url)
        if req.request_config is not None:
            payload["config"] = req.request_config
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    if req.run_at_local is not None:
        payload["run_at"] = validate_run_at_local(req.run_at_local, req.timezone)
        payload["timezone"] = "Asia/Kolkata"
    try:
        result = schedule_manager.update(sched_id, payload)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    if result is None:
        raise HTTPException(status_code=404, detail="Schedule not found")
    scheduler.notify_change()
    return result


@app.delete("/api/schedules/{sched_id}")
def delete_schedule(sched_id: str, cancel_active: bool = Query(default=False)):
    with global_claim_lock:
        if schedule_manager.get_by_id(sched_id) is None:
            raise HTTPException(status_code=404, detail="Schedule not found")
        active_tasks = task_manager.get_active_tasks_for_schedule(sched_id)
        if active_tasks and not cancel_active:
            raise HTTPException(
                status_code=409,
                detail="Schedule has an active crawl; use cancel_active=true to request cancellation",
            )
        cancellation_pending = bool(active_tasks)
        for task in active_tasks:
            task_manager.update_task(task["id"], status="CancellationRequested")
            cancellation_registry.request(task["id"])
        deleted = schedule_manager.delete(sched_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Schedule not found")
    scheduler.notify_change()
    payload = {
        "success": True,
        "cancellation_pending": cancellation_pending,
        "task_ids": [task["id"] for task in active_tasks],
    }
    if cancellation_pending:
        return JSONResponse(status_code=202, content=payload)
    return payload


@app.post("/api/schedules/{sched_id}/toggle")
def toggle_schedule(sched_id: str):
    result = schedule_manager.toggle(sched_id)
    if result is None:
        raise HTTPException(status_code=404, detail="Schedule not found")
    scheduler.notify_change()
    return result


@app.post("/api/schedules/{sched_id}/run-now")
async def run_schedule_now(sched_id: str):
    """Start a manual run. The schedule is retained (never deleted); a
    one-time schedule's automatic run is consumed. 409 if a run is active."""
    task_id = str(uuid.uuid4())
    with global_claim_lock:
        try:
            claimed, previous = schedule_manager.atomic_claim(sched_id, task_id, is_manual=True)
        except ScheduleNotFoundError as exc:
            raise HTTPException(status_code=404, detail="Schedule not found") from exc
        except ScheduleConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        try:
            # Build from the claimed record, not from a pre-lock snapshot, so
            # a concurrent schedule edit cannot launch stale configuration.
            req = build_crawl_request(claimed)
            task_manager.create_task(
                url=req.url,
                request_config=_task_config_from_request(req),
                schedule_id=sched_id,
                target_domain=extract_base_domain(normalize_url(req.url)),
                task_id=task_id,
            )
        except ValueError as exc:
            schedule_manager.rollback_claim(sched_id, previous)
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except Exception as exc:
            schedule_manager.rollback_claim(sched_id, previous)
            # Only removes the task if it was created and is still Queued.
            task_manager.delete_task(task_id)
            raise HTTPException(status_code=500, detail="Failed to start scheduled crawl") from exc

    # Async endpoint: we are on the event-loop thread, outside the claim lock.
    _start_schedule_worker(task_id, req)
    scheduler.notify_change()
    return {"task_id": task_id, "message": "Schedule triggered immediately"}


# ── Settings ──────────────────────────────────────────────────────────────────

@app.get("/api/settings")
def get_settings():
    return settings_manager.get_settings()


@app.put("/api/settings")
def update_settings(req: SettingsUpdateRequest):
    updates = req.model_dump(exclude_none=True)
    try:
        return settings_manager.update_settings(updates)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


@app.post("/api/settings/reset")
def reset_settings():
    return settings_manager.reset_settings()


# ── System ────────────────────────────────────────────────────────────────────

@app.get("/api/system/storage")
def get_storage():
    def _dir_size_mb(p: Path) -> float:
        if not p.exists():
            return 0.0
        total = 0
        for file_path in p.rglob("*"):
            if file_path.is_symlink() or not file_path.is_file():
                continue
            try:
                file_path.resolve().relative_to(p.resolve())
                total += file_path.stat().st_size
            except (OSError, ValueError):
                continue
        return round(total / (1024 * 1024), 2)

    reports_count = sum(
        1 for d in OUTPUT_DIR.iterdir() if d.is_dir()
    ) if OUTPUT_DIR.exists() else 0

    return {
        "reports_count": reports_count,
        "output_size_mb": _dir_size_mb(OUTPUT_DIR),
        "data_size_mb": _dir_size_mb(DATA_DIR),
        "checkpoint_exists": CHECKPOINT_FILE.exists() or any(CHECKPOINTS_DIR.glob("*.json")),
        "checkpoint_path": str(CHECKPOINTS_DIR),
    }


@app.post("/api/system/clear-checkpoint")
def clear_checkpoint():
    CHECKPOINTS_DIR.mkdir(parents=True, exist_ok=True)
    removed = 0
    for checkpoint in CHECKPOINTS_DIR.glob("*.json"):
        if checkpoint.is_file() and not checkpoint.is_symlink():
            checkpoint.unlink()
            removed += 1
    # Legacy checkpoint is removed only as part of explicit clear-all behavior.
    if CHECKPOINT_FILE.exists():
        CHECKPOINT_FILE.unlink()
        removed += 1
    return {"success": True, "removed": removed}


@app.delete("/api/system/checkpoints/{task_id}")
def clear_task_checkpoint(task_id: str):
    checkpoint = CHECKPOINTS_DIR / f"{task_id}.json"
    if checkpoint.exists():
        checkpoint.unlink()
        return {"success": True}
    return {"success": False, "message": "Checkpoint not found"}


# ── Page routes ───────────────────────────────────────────────────────────────

@app.get("/login", response_class=HTMLResponse)
def read_login():
    return _serve_html("login.html")

def _serve_html(filename: str) -> str:
    with open(FRONTEND_DIR / "pages" / filename, "r", encoding="utf-8") as f:
        return f.read()


@app.get("/", response_class=HTMLResponse)
def read_root():
    return _serve_html("index.html")


@app.get("/crawls", response_class=HTMLResponse)
def read_crawls():
    return _serve_html("crawls.html")


@app.get("/reports", response_class=HTMLResponse)
def read_reports():
    return _serve_html("reports.html")


@app.get("/schedules", response_class=HTMLResponse)
def read_schedules():
    return _serve_html("schedules.html")


@app.get("/settings", response_class=HTMLResponse)
def read_settings():
    return _serve_html("settings.html")


if __name__ == "__main__":
    import uvicorn
    reload_enabled = os.getenv("CRAWLMASTER_RELOAD", "0").lower() in {
        "1", "true", "yes", "on"
    }
    uvicorn.run(
        "backend.api.server:app",
        host="127.0.0.1",
        port=8000,
        reload=reload_enabled,
    )
