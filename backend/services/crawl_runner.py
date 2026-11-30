"""Crawl execution and report publication for API-triggered crawls."""

import asyncio
import hashlib
import logging
import shutil
import threading
import traceback
from datetime import datetime

from backend.api.schemas import CrawlRequest
from backend.core.config import CrawlerConfig, PipelineConfig
from backend.core.defaults import DEFAULTS
from backend.core.models import ErrorCode
from backend.crawler.orchestrator import CrawlOrchestrator
from backend.exporters.json_export import export_json
from backend.exporters.markdown_report import generate_markdown_report
from backend.paths import CHECKPOINTS_DIR, OUTPUT_DIR

logger = logging.getLogger(__name__)
_report_locks: dict[str, threading.Lock] = {}
_report_locks_guard = threading.Lock()


def _report_lock(domain: str) -> threading.Lock:
    with _report_locks_guard:
        return _report_locks.setdefault(domain, threading.Lock())


def _error_code(exc: BaseException) -> ErrorCode:
    """Map internal exceptions to the stable API error categories."""
    message = str(exc).lower()
    if isinstance(exc, (TimeoutError, asyncio.TimeoutError)) or "timeout" in message:
        return ErrorCode.TIMEOUT
    if any(marker in message for marker in (
        "private or reserved",
        "private, loopback",
        "metadata host",
        "ssrf",
    )):
        return ErrorCode.SSRF_BLOCKED
    if "all stages" in message or "stages exhausted" in message:
        return ErrorCode.ALL_STAGES_FAILED
    return ErrorCode.INTERNAL


def _error_detail(exc: BaseException) -> str:
    """Return safe diagnostics without exposing a full traceback to clients."""
    trace = traceback.format_exc()
    digest = hashlib.sha256(trace.encode("utf-8", errors="replace")).hexdigest()[:16]
    last_line = next((line.strip() for line in reversed(trace.splitlines()) if line.strip()), type(exc).__name__)
    return f"{last_line[:240]} (traceback_id={digest})"


def _finalize_task(task_id: str, status: str, **fields) -> None:
    # Import the compatibility module at call time so tests and the old
    # server entry point can replace managers without changing this service.
    from backend.api import server

    with server.global_claim_lock:
        server.task_manager.update_task(task_id, status=status, **fields)
        task = server.task_manager.get_task(task_id) or {}
        schedule_id = task.get("schedule_id")
        if schedule_id:
            schedule_status = {
                "Completed": "Completed",
                "Failed": "Failed",
                "Cancelled": "Cancelled",
                "CancellationTimedOut": "CancellationTimedOut",
            }.get(status)
            if schedule_status:
                server.schedule_manager.update_last_run_status(
                    schedule_id, schedule_status, task_id=task_id
                )
    if schedule_id:
        server.scheduler.notify_change()


async def _run_crawl_worker(task_id: str, req: CrawlRequest):
    from backend.api import server

    worker = asyncio.current_task()
    if worker is not None and server.worker_registry.get(task_id) is None:
        server.worker_registry.add(task_id, worker)
    try:
        async with server.crawl_semaphore:
            # CrawlOrchestrator is async-native.  Keep the crawl on the
            # server's event loop instead of creating one worker thread and a
            # second event loop per crawl.
            await _async_crawl_task(task_id, req)
    finally:
        event = server.cancellation_registry.get(task_id)
        task = server.task_manager.get_task(task_id) or {}
        if (event is not None and event.is_set()) or task.get("status") == "CancellationRequested":
            _finalize_task(
                task_id,
                status="Cancelled",
                cancelled_at=datetime.now().isoformat(),
                completed_at=datetime.now().isoformat(),
                error=None,
                error_code=None,
                error_detail=None,
            )
        server.cancellation_registry.remove(task_id)
        server.worker_registry.remove(task_id)


async def _async_crawl_task(task_id: str, req: CrawlRequest):
    from backend.api import server

    cancel_event = server.cancellation_registry.get(task_id)
    try:
        if cancel_event is not None and cancel_event.is_set():
            return
        server.task_manager.update_task(task_id, status="Running")
        stored = server.task_manager.get_task(task_id) or {}
        effective = stored.get("request_config") or {}
        saved = server.settings_manager.get_effective_pipeline_config()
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
            max_pages=effective.get("max_pages", DEFAULTS.max_pages),
            max_discovered_urls=effective.get("max_discovered_urls", DEFAULTS.max_discovered_urls),
            max_depth=effective.get("max_depth", DEFAULTS.max_depth),
            max_time_minutes=effective.get("max_time", DEFAULTS.max_time),
            request_delay=effective.get("delay", DEFAULTS.delay),
            max_concurrent=effective.get("concurrent", DEFAULTS.concurrent),
            cancellation_grace_seconds=effective.get(
                "cancellation_grace_seconds", DEFAULTS.cancellation_grace_seconds
            ),
            respect_robots=not effective.get("no_robots", False),
            pipeline=pipeline_config,
            checkpoint_file=str(CHECKPOINTS_DIR / f"{task_id}.json"),
        )
        orchestrator = CrawlOrchestrator(config=crawler_config, pipeline_config=pipeline_config)
        start_time = datetime.now()

        def progress_callback(completed, total, current_url):
            progress_pct = int((completed / total) * 100) if total > 0 else 0
            server.task_manager.update_task(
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

        tmp_dir = OUTPUT_DIR / f"_tmp_{task_id}"
        backup_dir = OUTPUT_DIR / f"_old_{task_id}"
        final_dir = OUTPUT_DIR / report.domain
        shutil.rmtree(tmp_dir, ignore_errors=True)
        shutil.rmtree(backup_dir, ignore_errors=True)
        tmp_dir.mkdir(parents=True, exist_ok=True)
        try:
            json_path = export_json(report, tmp_dir)
            generate_markdown_report(report, tmp_dir)
            server.report_manager.generate_summary_json(report.domain, json_path, report=report)
            if cancel_event is not None and cancel_event.is_set():
                shutil.rmtree(tmp_dir, ignore_errors=True)
                return
            with _report_lock(report.domain):
                if final_dir.exists():
                    final_dir.rename(backup_dir)
                try:
                    tmp_dir.rename(final_dir)
                except Exception:
                    if backup_dir.exists() and not final_dir.exists():
                        backup_dir.rename(final_dir)
                    raise
                shutil.rmtree(backup_dir, ignore_errors=True)
        except Exception:
            shutil.rmtree(tmp_dir, ignore_errors=True)
            raise

        duration_secs = int((datetime.now() - start_time).total_seconds())
        mins, secs = divmod(duration_secs, 60)
        _finalize_task(
            task_id,
            status="Completed",
            progress=100,
            pages_crawled=report.total_pages_crawled,
            completed_at=datetime.now().isoformat(),
            duration=f"{mins:02d}:{secs:02d}",
            report_domain=report.domain,
        )
    except Exception as exc:
        if cancel_event is not None and cancel_event.is_set():
            return
        logger.exception("Crawl task %s failed", task_id)
        _finalize_task(
            task_id,
            status="Failed",
            error=str(exc),
            error_code=_error_code(exc).value,
            error_detail=_error_detail(exc),
            completed_at=datetime.now().isoformat(),
        )
