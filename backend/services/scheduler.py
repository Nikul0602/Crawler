"""Event-driven schedule dispatcher for the API application."""

import asyncio
import logging
import time
import uuid
from datetime import datetime, timezone
from typing import Optional

from backend.services.exceptions import ScheduleConflictError, ScheduleNotFoundError

logger = logging.getLogger(__name__)


class Scheduler:
    """Sleep until schedules are due and dispatch them on the main loop."""

    MAX_SLEEP_SECONDS = 60.0
    RETRY_SECONDS = 5.0

    def __init__(self):
        self._wake_event: Optional[asyncio.Event] = None
        self._stop_event: Optional[asyncio.Event] = None
        self._main_loop: Optional[asyncio.AbstractEventLoop] = None
        self._last_cleanup = 0.0

    def reset_for_startup(self, loop: asyncio.AbstractEventLoop) -> None:
        self._wake_event = asyncio.Event()
        self._stop_event = asyncio.Event()
        self._main_loop = loop

    async def loop(self) -> None:
        from backend.api import server

        while not self._stop_event.is_set():
            now = time.monotonic()
            if now - self._last_cleanup >= 86400:
                settings = server.settings_manager._load_raw()
                server.task_manager.cleanup(
                    retention_days=int(settings.get("task_retention_days", 30)),
                    retention_max=int(settings.get("task_retention_max", 500)),
                )
                self._last_cleanup = now
            self._wake_event.clear()
            try:
                next_due = await asyncio.to_thread(server.schedule_manager.get_next_due_at)
            except Exception:
                logger.exception("Scheduler failed to read schedules")
                next_due = None
            if next_due is None:
                await self._wait_for_wake_or_stop(self.MAX_SLEEP_SECONDS)
                continue
            delay = (next_due - datetime.now(timezone.utc)).total_seconds()
            if delay > 0:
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
                await self._wait_for_wake_or_stop(self.RETRY_SECONDS)

    async def _wait_for_wake_or_stop(self, timeout: float) -> None:
        wake_task = asyncio.create_task(self._wake_event.wait())
        stop_task = asyncio.create_task(self._stop_event.wait())
        try:
            await asyncio.wait(
                {wake_task, stop_task}, timeout=max(0.0, timeout),
                return_when=asyncio.FIRST_COMPLETED,
            )
        finally:
            for pending in (wake_task, stop_task):
                if not pending.done():
                    pending.cancel()
            await asyncio.gather(wake_task, stop_task, return_exceptions=True)

    def _dispatch_due(self) -> list[dict]:
        from backend.api import server

        dispatches: list[dict] = []
        with server.global_claim_lock:
            for schedule in server.schedule_manager.get_due_schedules():
                sid = schedule["id"]
                task_id = str(uuid.uuid4())
                try:
                    claimed, previous = server.schedule_manager.atomic_claim(
                        sid, task_id, is_manual=False
                    )
                except (ScheduleConflictError, ScheduleNotFoundError):
                    continue
                try:
                    req = server.build_crawl_request(claimed)
                    server.task_manager.create_task(
                        url=req.url,
                        request_config=server._task_config_from_request(req),
                        schedule_id=sid,
                        target_domain=server.extract_base_domain(
                            server.normalize_url(req.url)
                        ),
                        task_id=task_id,
                    )
                except ValueError:
                    server.schedule_manager.rollback_claim(sid, previous)
                    try:
                        server.schedule_manager.update_fields(sid, {
                            "last_run_status": "Invalid URL",
                            "next_run_at": None,
                            "automatic_dispatched": True,
                        })
                    except ScheduleNotFoundError:
                        pass
                    continue
                except Exception:
                    logger.exception("Failed to create task for schedule %s", sid)
                    server.schedule_manager.rollback_claim(sid, previous)
                    continue
                dispatches.append({"task_id": task_id, "schedule": claimed, "request": req})
        return dispatches

    def _start_worker_on_main_loop(self, dispatch: dict) -> None:
        from backend.api import server
        server._start_schedule_worker(dispatch["task_id"], dispatch["request"])

    def notify_change(self) -> None:
        loop, wake = self._main_loop, self._wake_event
        if loop is None or wake is None or loop.is_closed():
            return
        try:
            loop.call_soon_threadsafe(wake.set)
        except RuntimeError:
            pass

    async def shutdown(self) -> None:
        if self._stop_event is not None:
            self._stop_event.set()
        if self._wake_event is not None:
            self._wake_event.set()
