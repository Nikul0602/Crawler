"""Task manager — persists crawl job state to data/tasks.json.

Uses atomic JSON writes via backend.services.storage to prevent file
corruption on crash.  Every mutating operation holds the per-file lock
inside write_json_atomic.

Concurrency: every public method holds the injected re-entrant lock. The
module-level singleton shares ``global_claim_lock`` with ScheduleManager so
the schedule claim sequence (check active runs -> claim -> create task ->
rollback) is atomic within this process.

Storage shape: a JSON dictionary keyed by task ID (unchanged). The in-memory
``self.tasks`` dictionary is the source of truth after startup; the file is
NOT re-read on every call because ``_load_tasks()`` performs startup zombie
clean-up that must only run once.
"""

import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from backend.paths import TASKS_FILE
from backend.services.storage import write_json_atomic, read_json_safe

ACTIVE_STATUSES = {"Queued", "Running", "CancellationRequested"}


class TaskManager:
    def __init__(self, storage_file: str | Path = TASKS_FILE, lock=None):
        self._lock = lock or threading.RLock()
        self.storage_file = Path(storage_file)
        self.progress_write_interval = 2.0
        self._last_progress_write: Optional[float] = None
        self._live_progress: Dict[str, Dict[str, Any]] = {}
        with self._lock:
            self.tasks: Dict[str, Any] = self._load_tasks()

    # ── Internal helpers ────────────────────────────────────────────────────

    def _load_tasks(self) -> Dict[str, Any]:
        tasks = read_json_safe(self.storage_file, {})
        if not isinstance(tasks, dict):
            tasks = {}

        # Clean up zombie tasks from previous server runs
        has_zombies = False
        for task in tasks.values():
            if task.get("status") in ["Running", "Queued"]:
                task["status"] = "Failed"
                task["error"] = "Server restarted before completion."
                task["completed_at"] = datetime.now().isoformat()
                has_zombies = True
            elif task.get("status") == "CancellationRequested":
                # The worker died with the previous process; without this a
                # stale CancellationRequested task would block its schedule
                # (has_active_run / Run Now 409) forever.
                task["status"] = "Cancelled"
                task["cancelled_at"] = task.get("cancelled_at") or datetime.now().isoformat()
                task["completed_at"] = datetime.now().isoformat()
                has_zombies = True

        if has_zombies:
            self.tasks = tasks
            self._save_tasks()

        return tasks

    def _save_tasks(self):
        write_json_atomic(self.storage_file, self.tasks)

    # ── Public API ──────────────────────────────────────────────────────────

    def create_task(
        self,
        url: str,
        request_config: Optional[Dict[str, Any]] = None,
        schedule_id: Optional[str] = None,
        target_domain: Optional[str] = None,
        task_id: Optional[str] = None,
    ) -> str:
        """Create a new task and return its ID.

        ``task_id`` may be supplied by the caller (schedule claim flow) so the
        schedule can record the ID before the task exists.
        """
        with self._lock:
            tid = task_id or str(uuid.uuid4())
            if tid in self.tasks:
                raise ValueError(f"Task {tid} exists")
            self.tasks[tid] = {
                "id": tid,
                "url": url,
                "status": "Queued",          # Queued | Running | CancellationRequested | Cancelled | Completed | Failed
                "progress": 0,
                "pages_crawled": 0,
                "started_at": datetime.now().isoformat(),
                "completed_at": None,
                "duration": None,
                "error": None,
                "error_code": None,
                "error_detail": None,
                # Extra fields for re-run and report linking
                "request_config": dict(request_config or {}),
                "report_domain": None,
                "target_domain": target_domain,
                "schedule_id": schedule_id,
                "cancelled_at": None,
            }
            try:
                self._save_tasks()
            except Exception:
                self.tasks.pop(tid, None)
                raise
            return tid

    def update_task(self, task_id: str, **kwargs):
        with self._lock:
            if task_id in self.tasks:
                progress_only = kwargs and set(kwargs) <= {"progress", "pages_crawled"}
                for key, value in kwargs.items():
                    self.tasks[task_id][key] = value
                if progress_only:
                    self._live_progress[task_id] = {
                        key: self.tasks[task_id].get(key)
                        for key in ("progress", "pages_crawled")
                    }
                    now = time.monotonic()
                    if (
                        self._last_progress_write is not None
                        and now - self._last_progress_write < self.progress_write_interval
                    ):
                        return
                    self._last_progress_write = now
                self._save_tasks()
                if not progress_only:
                    self._live_progress.pop(task_id, None)

    def update_task_status(self, task_id: str, status: str):
        self.update_task(task_id, status=status)

    def get_task(self, task_id: str) -> Optional[Any]:
        """Return a shallow copy of a task (callers must not mutate storage)."""
        with self._lock:
            task = self.tasks.get(task_id)
            if task is None:
                return None
            result = dict(task)
            result.update(self._live_progress.get(task_id, {}))
            return result

    def get_task_by_id(self, task_id: str) -> Optional[Dict[str, Any]]:
        return self.get_task(task_id)

    def get_all_tasks(self) -> List[Any]:
        """Return copies of all tasks sorted by started_at descending (newest first).

        Copies are returned so API-level enrichment fields (schedule_state,
        schedule_enabled, ...) are never persisted into tasks.json.
        """
        with self._lock:
            tasks_list = []
            for task_id, task in self.tasks.items():
                result = dict(task)
                result.update(self._live_progress.get(task_id, {}))
                tasks_list.append(result)
        tasks_list.sort(key=lambda x: x.get("started_at") or "", reverse=True)
        return tasks_list

    def delete_task(self, task_id: str) -> bool:
        """Delete a task only if it is not currently Running.

        Returns True if the task was deleted, False otherwise.
        """
        with self._lock:
            task = self.tasks.get(task_id)
            if task is None:
                return False
            if task.get("status") in {"Running", "CancellationRequested"}:
                return False
            del self.tasks[task_id]
            self._save_tasks()
            return True

    def rerun_task(self, task_id: str) -> Optional[Dict[str, Any]]:
        """Return the stored request_config for a task so the caller can
        create a new task with identical parameters.  Returns None if the
        task does not exist or has no stored config.
        """
        with self._lock:
            task = self.tasks.get(task_id)
            if task is None:
                return None
            cfg = task.get("request_config")
            return dict(cfg) if cfg else None

    def get_active_domains(self) -> set:
        """Return domains with queued or active crawls."""
        with self._lock:
            domains = set()
            for task in self.tasks.values():
                if task.get("status") in ACTIVE_STATUSES:
                    domain = task.get("report_domain") or task.get("target_domain")
                    if domain:
                        domains.add(domain)
            return domains

    def cleanup(self, retention_days: int = 30, retention_max: int = 500) -> int:
        """Delete old terminal tasks and enforce the terminal-task maximum."""
        cutoff = datetime.now().timestamp() - retention_days * 86400
        with self._lock:
            terminal = [
                (task_id, task) for task_id, task in self.tasks.items()
                if task.get("status") not in ACTIVE_STATUSES
            ]
            remove: set[str] = set()
            for task_id, task in terminal:
                timestamp = task.get("completed_at") or task.get("started_at")
                try:
                    if datetime.fromisoformat(timestamp).timestamp() < cutoff:
                        remove.add(task_id)
                except (TypeError, ValueError):
                    continue
            remaining = [(task_id, task) for task_id, task in terminal if task_id not in remove]
            remaining.sort(key=lambda item: item[1].get("completed_at") or "", reverse=True)
            remove.update(task_id for task_id, _ in remaining[retention_max:])
            for task_id in remove:
                self.tasks.pop(task_id, None)
                self._live_progress.pop(task_id, None)
            if remove:
                self._save_tasks()
            return len(remove)

    def get_active_tasks_for_schedule(self, schedule_id: str) -> list[Dict[str, Any]]:
        with self._lock:
            return [
                dict(task) for task in self.tasks.values()
                if task.get("schedule_id") == schedule_id
                and task.get("status") in ACTIVE_STATUSES
            ]

    def get_active_schedule_ids(self) -> set:
        """Return IDs of schedules that currently own a Queued/Running/
        CancellationRequested task."""
        with self._lock:
            return {
                task.get("schedule_id") for task in self.tasks.values()
                if task.get("schedule_id") and task.get("status") in ACTIVE_STATUSES
            }


from backend.services.claim_lock import global_claim_lock  # noqa: E402

task_manager = TaskManager(lock=global_claim_lock)
