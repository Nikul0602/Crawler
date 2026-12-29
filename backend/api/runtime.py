"""Compatibility runtime state shared by the application and route groups."""

import asyncio
import os
import threading

from backend.api.auth import (
    SESSION_COOKIE,
    configured_token,
    cookie_should_be_secure,
    create_session,
    demo_mode_enabled,
    is_authenticated,
    same_origin_request,
    session_ttl_seconds,
)
from backend.api.schedule_utils import build_crawl_request as _build_crawl_request, task_config_from_request, validate_run_at_local
from backend.api.schemas import CrawlRequest
from backend.core.defaults import DEFAULTS
from backend.core.cancellation_utils import *  # noqa: F401,F403
from backend.discovery.url_utils import extract_base_domain, normalize_url
from backend.paths import CHECKPOINT_FILE, CHECKPOINTS_DIR, DATA_DIR, FRONTEND_DIR, OUTPUT_DIR
from backend.services.claim_lock import global_claim_lock
from backend.services.exceptions import ScheduleConflictError, ScheduleNotFoundError
from backend.services.settings_manager import settings_manager
from backend.services.schedule_manager import schedule_manager
from backend.services.task_manager import task_manager
from backend.services.report_manager import report_manager
from backend.services.worker_registry import cancellation_registry, worker_registry
from backend.services.crawl_runner import _async_crawl_task, _finalize_task, _run_crawl_worker
from backend.services.scheduler import Scheduler
from backend.services.url_validator import validate_crawl_url


def _start_schedule_worker(task_id: str, req: CrawlRequest) -> None:
    from backend.api import server
    cancellation_registry.register(task_id)
    worker = asyncio.create_task(server._run_crawl_worker(task_id, req))
    worker_registry.add(task_id, worker)
    worker.add_done_callback(lambda _, tid=task_id: worker_registry.remove(tid))


_task_config_from_request = task_config_from_request


def build_crawl_request(schedule: dict) -> CrawlRequest:
    from backend.api import server
    return _build_crawl_request(schedule, url_validator=server.validate_crawl_url)


scheduler = Scheduler()
try:
    MAX_ACTIVE_CRAWLS = max(1, int(os.getenv("MAX_ACTIVE_CRAWLS", "2")))
except ValueError:
    MAX_ACTIVE_CRAWLS = 2
MAX_QUEUED_CRAWLS = 50
crawl_semaphore = asyncio.Semaphore(MAX_ACTIVE_CRAWLS)

_report_locks: dict[str, threading.Lock] = {}
_report_locks_guard = threading.Lock()


def _report_lock(domain: str) -> threading.Lock:
    with _report_locks_guard:
        return _report_locks.setdefault(domain, threading.Lock())
