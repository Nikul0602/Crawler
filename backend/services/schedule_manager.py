"""Schedule manager — persists crawl schedules to data/schedules.json.

Scheduling engine features:
- Pure asyncio loop inside FastAPI lifespan (no APScheduler dependency).
- Atomic claim: ``atomic_claim()`` validates eligibility, checks for an active
  run and records the dispatched task_id while holding the shared
  ``global_claim_lock`` so Run Now and the automatic scheduler can never
  start two runs for the same schedule.
- One-time schedules (``frequency="once"`` + ``run_at``) are retained after
  they run; ``automatic_dispatched=True`` and ``next_run_at=None`` mark the
  automatic run as consumed.
- Legacy cron/recurring records are preserved but disabled and flagged with
  ``needs_migration`` at startup; they are never silently converted or run.
- Basic cron next-run calculation: tries croniter if available, falls back to
  simple timedelta for daily / weekly / monthly / custom.

Storage shape: a JSON dictionary keyed by schedule ID (unchanged).
"""

import uuid
import threading
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from backend.paths import SCHEDULES_FILE
from backend.services.storage import write_json_atomic, read_json_safe
from backend.services.exceptions import ScheduleConflictError, ScheduleNotFoundError

# Attempt to import croniter for accurate cron parsing
try:
    from croniter import croniter as _croniter  # type: ignore
    _HAS_CRONITER = True
except ImportError:
    _HAS_CRONITER = False

ACTIVE_TASK_STATUSES = {"Queued", "Running", "CancellationRequested"}


# ── Cron next-run helpers ────────────────────────────────────────────────────

def _next_run_from_cron(cron_expr: str, base: datetime) -> datetime:
    """Compute the next run datetime after *base* for *cron_expr*.

    Falls back to simple timedelta if croniter is not installed.
    """
    if _HAS_CRONITER:
        try:
            itr = _croniter(cron_expr, base)
            return itr.get_next(datetime)
        except Exception:
            pass
    raise ValueError("croniter is required for custom cron schedules")


def _validate_cron_expr(cron_expr: str) -> None:
    # ``0`` was previously left in the UI field as a placeholder. Keep
    # accepting it for compatibility while the custom-cron controls are
    # disabled in the frontend; it is handled as the normal daily fallback.
    if str(cron_expr).strip() == "0":
        return
    if not _HAS_CRONITER:
        raise ValueError("croniter is required for custom cron schedules")
    try:
        _croniter(cron_expr, _now_utc())
    except Exception as exc:
        raise ValueError(f"Invalid cron expression: {exc}") from exc


def _next_run_from_frequency(frequency: str, cron_expr: str, base: datetime) -> datetime:
    """Compute next run based on frequency shorthand or cron_expr."""
    if frequency == "daily":
        return base + timedelta(days=1)
    if frequency == "weekly":
        return base + timedelta(weeks=1)
    if frequency == "monthly":
        # Advance by approximately one month
        month = base.month + 1 if base.month < 12 else 1
        year = base.year + 1 if base.month == 12 else base.year
        try:
            return base.replace(year=year, month=month)
        except ValueError:
            # Handle Feb 29 → Feb 28
            import calendar
            last_day = calendar.monthrange(year, month)[1]
            return base.replace(year=year, month=month, day=min(base.day, last_day))
    if frequency == "custom" and cron_expr:
        if str(cron_expr).strip() == "0":
            return base + timedelta(days=1)
        return _next_run_from_cron(cron_expr, base)
    # Default: daily
    return base + timedelta(days=1)


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.isoformat()


def _parse_one_time(value: str, timezone_name: str = "UTC") -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("run_at is required")
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError("run_at must be a valid date and time") from exc
    if parsed.tzinfo is None:
        try:
            from zoneinfo import ZoneInfo
            parsed = parsed.replace(tzinfo=ZoneInfo(timezone_name or "UTC"))
        except Exception as exc:
            raise ValueError(f"Unknown timezone: {timezone_name}") from exc
    return parsed.astimezone(timezone.utc)


def parse_utc(value: Optional[str]) -> Optional[datetime]:
    """Parse an ISO timestamp into an aware UTC datetime (None on failure)."""
    if not value or not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _is_auto_eligible(sched: Dict[str, Any]) -> bool:
    """True when the automatic scheduler may consider this schedule."""
    return bool(
        sched.get("enabled")
        and sched.get("next_run_at")
        and not sched.get("automatic_dispatched")
        and not sched.get("needs_migration")
    )


# ── ScheduleManager ──────────────────────────────────────────────────────────

class ScheduleManager:
    def __init__(self, storage_file: Path = SCHEDULES_FILE, lock=None, task_manager=None):
        self.storage_file = Path(storage_file)
        self._lock = lock or threading.RLock()
        # Backwards-compatible alias: all former ``_store_lock`` users now use
        # the injected shared lock.
        self._store_lock = self._lock
        self._task_manager = task_manager

    # ── Internal helpers ─────────────────────────────────────────────────────

    @property
    def tasks(self):
        """Task manager used for active-run checks (lazy to avoid circular imports)."""
        if self._task_manager is None:
            from backend.services.task_manager import task_manager
            self._task_manager = task_manager
        return self._task_manager

    def _load(self) -> Dict[str, Any]:
        data = read_json_safe(self.storage_file, {})
        return data if isinstance(data, dict) else {}

    def _save(self, data: Dict[str, Any]):
        write_json_atomic(self.storage_file, data)

    def _new_id(self) -> str:
        return "sched_" + uuid.uuid4().hex[:8]

    def _validate_config(self, cfg: Dict[str, Any]) -> Dict[str, Any]:
        cfg = cfg or {}
        validated = {
            "max_pages": max(1, min(int(cfg.get("max_pages", 200)), 5000)),
            "max_depth": max(1, min(int(cfg.get("max_depth", 5)), 20)),
            "concurrent": max(1, min(int(cfg.get("concurrent", 3)), 20)),
            "delay": max(0.0, min(float(cfg.get("delay", 1.5)), 60.0)),
            "no_robots": bool(cfg.get("no_robots", False)),
        }
        if cfg.get("max_time") is not None:
            validated["max_time"] = max(1, min(int(cfg.get("max_time")), 1440))
        return validated

    @staticmethod
    def parse_utc(value: Optional[str]) -> Optional[datetime]:
        return parse_utc(value)

    # ── Public API ────────────────────────────────────────────────────────────

    def get_all(self) -> List[Any]:
        with self._lock:
            schedules = list(self._load().values())
        schedules.sort(key=lambda s: s.get("created_at", ""), reverse=True)
        return schedules

    def get_all_dict(self) -> Dict[str, Any]:
        with self._lock:
            return dict(self._load())

    def get_by_id(self, sid: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            schedule = self._load().get(sid)
            return dict(schedule) if schedule else None

    def update_fields(self, sid: str, fields: Dict[str, Any]) -> Dict[str, Any]:
        """Low-level partial update (no validation). Raises ScheduleNotFoundError."""
        with self._lock:
            store = self._load()
            if sid not in store:
                raise ScheduleNotFoundError(sid)
            store[sid].update(fields)
            self._save(store)
            return dict(store[sid])

    def create(self, data: Dict[str, Any]) -> Dict[str, Any]:
        timezone_name = str(data.get("timezone", "UTC") or "UTC")
        run_at_value = data.get("run_at")
        if run_at_value:
            run_at = _parse_one_time(str(run_at_value), timezone_name)
            if run_at <= _now_utc():
                raise ValueError("run_at must be in the future")
            now = _now_utc()
            sched: Dict[str, Any] = {
                "id": self._new_id(),
                "name": str(data.get("name", "")).strip() or "Unnamed Schedule",
                "url": str(data.get("url", "")).strip(),
                "enabled": True,
                "frequency": "once",
                "cron_expr": "",
                "run_at": _iso(run_at),
                "timezone": timezone_name,
                "config": self._validate_config(data.get("config", {})),
                "created_at": _iso(now),
                "last_run_at": None,
                "last_run_status": None,
                "last_task_id": None,
                "next_run_at": _iso(run_at),
                "automatic_dispatched": False,
            }
            with self._lock:
                store = self._load()
                store[sched["id"]] = sched
                self._save(store)
            return sched

        frequency = data.get("frequency", "daily")
        if frequency not in {"daily", "weekly", "monthly", "custom"}:
            raise ValueError("Unsupported schedule frequency")
        cron_expr = data.get("cron_expr", "")
        if not cron_expr:
            # Generate a sensible default cron expression
            _freq_to_cron = {
                "daily": "0 2 * * *",
                "weekly": "0 2 * * 1",
                "monthly": "0 2 1 * *",
            }
            cron_expr = _freq_to_cron.get(frequency, "0 2 * * *")

        if frequency == "custom":
            if not cron_expr:
                raise ValueError("cron_expr is required for custom schedules")
            _validate_cron_expr(cron_expr)

        now = _now_utc()
        next_run = _next_run_from_frequency(frequency, cron_expr, now)

        sched: Dict[str, Any] = {
            "id": self._new_id(),
            "name": str(data.get("name", "")).strip() or "Unnamed Schedule",
            "url": str(data.get("url", "")).strip(),
            "enabled": True,
            "frequency": frequency,
            "cron_expr": cron_expr,
            "config": self._validate_config(data.get("config", {})),
            "timezone": data.get("timezone", "UTC"),
            "created_at": _iso(now),
            "last_run_at": None,
            "last_run_status": None,
            "last_task_id": None,
            "next_run_at": _iso(next_run),
        }

        with self._lock:
            store = self._load()
            store[sched["id"]] = sched
            self._save(store)

        return sched

    def update(self, sched_id: str, data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        with self._lock:
            store = self._load()
            sched = store.get(sched_id)
            if not sched:
                return None
            if "name" in data and data["name"] is not None:
                sched["name"] = str(data["name"]).strip() or sched["name"]
            if "url" in data and data["url"]:
                sched["url"] = str(data["url"]).strip()
            if "frequency" in data and data["frequency"] is not None:
                if data["frequency"] not in {"daily", "weekly", "monthly", "custom"}:
                    raise ValueError("Unsupported schedule frequency")
                sched["frequency"] = data["frequency"]
            if "cron_expr" in data and data["cron_expr"] is not None:
                sched["cron_expr"] = data["cron_expr"]
            if "config" in data and data["config"] is not None:
                sched["config"] = self._validate_config(data["config"])
            if "enabled" in data and data["enabled"] is not None:
                sched["enabled"] = bool(data["enabled"])

            if "run_at" in data and data.get("run_at"):
                timezone_name = str(data.get("timezone") or sched.get("timezone", "UTC") or "UTC")
                run_at = _parse_one_time(str(data["run_at"]), timezone_name)
                if run_at <= _now_utc():
                    raise ValueError("run_at must be in the future")
                sched["frequency"] = "once"
                sched["cron_expr"] = ""
                sched["run_at"] = _iso(run_at)
                sched["timezone"] = timezone_name
                sched["next_run_at"] = _iso(run_at)
                # A new run time re-arms the automatic dispatch and completes
                # any legacy migration (the record is now a valid one-time job).
                sched["automatic_dispatched"] = False
                for legacy_key in ("legacy", "legacy_cron", "needs_migration"):
                    sched.pop(legacy_key, None)
                store[sched_id] = sched
                self._save(store)
                return sched

            # Recalculate next run if timing fields changed
            if "frequency" in data or "cron_expr" in data:
                if sched["frequency"] == "custom":
                    if not sched.get("cron_expr"):
                        raise ValueError("cron_expr is required for custom schedules")
                    _validate_cron_expr(sched["cron_expr"])
                base = _now_utc()
                sched["next_run_at"] = _iso(
                    _next_run_from_frequency(
                        sched["frequency"], sched["cron_expr"], base
                    )
                )

            store[sched_id] = sched
            self._save(store)
        return sched

    def delete(self, sched_id: str) -> bool:
        with self._lock:
            store = self._load()
            if sched_id not in store:
                return False
            del store[sched_id]
            self._save(store)
        return True

    def toggle(self, sched_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            store = self._load()
            sched = store.get(sched_id)
            if not sched:
                return None
            sched["enabled"] = not sched.get("enabled", True)
            store[sched_id] = sched
            self._save(store)
        return sched

    def get_due_schedules(self) -> List[Any]:
        """Return enabled, non-dispatched schedules whose next_run_at is at or before now."""
        now = _now_utc()
        due = []
        with self._lock:
            schedules = list(self._load().values())
        for sched in schedules:
            if not _is_auto_eligible(sched):
                continue
            next_run = parse_utc(sched.get("next_run_at"))
            if next_run is not None and next_run <= now:
                due.append(sched)
        return due

    def get_next_due_at(self) -> Optional[datetime]:
        """Earliest next_run_at among schedules eligible for automatic dispatch."""
        with self._lock:
            schedules = list(self._load().values())
        times = [
            t for t in (parse_utc(s.get("next_run_at")) for s in schedules if _is_auto_eligible(s))
            if t is not None
        ]
        return min(times) if times else None

    def claim_schedule(self, sched_id: str, task_id: str) -> Optional[Dict[str, Any]]:
        """Atomically advance next_run_at and record the dispatched task_id.

        Legacy helper retained for compatibility; new code uses atomic_claim().
        """
        with self._lock:
            store = self._load()
            sched = store.get(sched_id)
            if not sched:
                return None
            if sched.get("last_run_status") == "Running":
                return None

            now = _now_utc()
            sched["last_run_at"] = _iso(now)
            sched["last_task_id"] = task_id
            sched["last_run_status"] = "Running"
            if sched.get("frequency") == "once":
                sched["next_run_at"] = None
                sched["automatic_dispatched"] = True
            else:
                sched["next_run_at"] = _iso(_next_run_from_frequency(
                    sched.get("frequency", "daily"), sched.get("cron_expr", ""), now
                ))

            store[sched_id] = sched
            self._save(store)
        return sched

    def claim_due_schedule(self, sched_id: str, task_id: str) -> Optional[Dict[str, Any]]:
        """Re-check and claim a due schedule in one locked operation.

        Legacy helper retained for compatibility; new code uses atomic_claim().
        """
        with self._lock:
            store = self._load()
            sched = store.get(sched_id)
            if not sched or not _is_auto_eligible(sched):
                return None
            due_at = parse_utc(sched.get("next_run_at"))
            if due_at is None or due_at > _now_utc():
                return None
            now = _now_utc()
            sched["last_run_at"] = _iso(now)
            sched["last_task_id"] = task_id
            if sched.get("frequency") == "once":
                sched["next_run_at"] = None
                sched["automatic_dispatched"] = True
            else:
                sched["next_run_at"] = _iso(_next_run_from_frequency(
                    sched.get("frequency", "daily"), sched.get("cron_expr", ""), now
                ))
            sched["last_run_status"] = "Running"
            store[sched_id] = sched
            self._save(store)
            return sched

    def atomic_claim(self, schedule_id: str, task_id: str, is_manual: bool) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        """Claim a schedule for one run and return ``(claimed, previous)``.

        Automatic claims require the schedule to be enabled, due and not yet
        automatically dispatched. Manual (Run Now) claims skip those checks.
        Both reject the claim when an active run already exists.

        Raises ScheduleNotFoundError / ScheduleConflictError (never HTTP errors).
        """
        with self._lock:
            store = self._load()
            sched = store.get(schedule_id)
            if not sched:
                raise ScheduleNotFoundError(schedule_id)
            previous = dict(sched)

            if not is_manual:
                if not sched.get("enabled", True):
                    raise ScheduleConflictError("Schedule is paused")
                if sched.get("needs_migration"):
                    raise ScheduleConflictError("Legacy schedule needs migration")
                if sched.get("automatic_dispatched"):
                    raise ScheduleConflictError("Schedule was already automatically dispatched")
                due_at = parse_utc(sched.get("next_run_at"))
                if due_at is None or due_at > _now_utc():
                    raise ScheduleConflictError("Schedule is not due")

            # task_manager shares the same re-entrant lock: safe to call here.
            if self.tasks.get_active_tasks_for_schedule(schedule_id):
                raise ScheduleConflictError("An active run already exists")

            now = _iso(_now_utc())
            sched["last_task_id"] = task_id
            sched["last_run_at"] = now
            sched["last_run_status"] = "Running"
            if sched.get("frequency") == "once":
                sched["automatic_dispatched"] = True
                sched["next_run_at"] = None
            elif not is_manual:
                # Recurring (non-legacy) record: advance so it is not re-dispatched.
                sched["next_run_at"] = _iso(_next_run_from_frequency(
                    sched.get("frequency", "daily"), sched.get("cron_expr", ""), _now_utc()
                ))

            store[schedule_id] = sched
            self._save(store)
            return dict(sched), previous

    def rollback_claim(self, schedule_id: str, previous: Dict[str, Any]) -> None:
        """Restore only the claim fields written by atomic_claim()."""
        with self._lock:
            store = self._load()
            if schedule_id not in store:
                return
            s = store[schedule_id]
            s["last_task_id"] = previous.get("last_task_id")
            s["last_run_at"] = previous.get("last_run_at")
            s["last_run_status"] = previous.get("last_run_status")
            s["next_run_at"] = previous.get("next_run_at")
            s["automatic_dispatched"] = previous.get("automatic_dispatched", False)
            self._save(store)

    def update_last_run_status(self, sched_id: str, status: str, task_id: Optional[str] = None):
        """Record a run outcome. When *task_id* is given, only the schedule's
        current run (``last_task_id``) may update the status."""
        with self._lock:
            store = self._load()
            sched = store.get(sched_id)
            if not sched:
                return
            if task_id is not None and sched.get("last_task_id") not in (None, task_id):
                return
            sched["last_run_status"] = status
            store[sched_id] = sched
            self._save(store)

    def _load_with_legacy_handling(self) -> Dict[str, Any]:
        """Flag legacy cron/recurring records: preserved, disabled, never auto-run.

        Caller must hold ``self._lock``.
        """
        data = self._load()
        migrated = False
        for s in data.values():
            if s.get("legacy"):
                continue
            cron = s.get("cron_expr")
            if cron not in (None, ""):
                s["legacy"] = True
                if str(cron).strip() != "0":
                    s["legacy_cron"] = cron
                s["enabled"] = False
                s["next_run_at"] = None
                s["needs_migration"] = True
                migrated = True
        if migrated:
            self._save(data)
        return data

    def migrate_legacy(self) -> None:
        with self._lock:
            self._load_with_legacy_handling()

    def reconcile_on_startup(self) -> None:
        """Run legacy handling and fix schedules stuck in ``Running``.

        Called from the FastAPI lifespan after TaskManager has converted
        zombie Running/Queued tasks to Failed.
        """
        with self._lock:
            store = self._load_with_legacy_handling()
            tasks = {t["id"]: t for t in self.tasks.get_all_tasks() if t.get("id")}
            changed = False
            for s in store.values():
                if s.get("last_run_status") != "Running":
                    continue
                tid = s.get("last_task_id")
                task = tasks.get(tid) if tid else None
                if task is None:
                    s["last_run_status"] = "Failed"
                    changed = True
                elif task.get("status") not in ACTIVE_TASK_STATUSES:
                    s["last_run_status"] = task.get("status")
                    changed = True
            if changed:
                self._save(store)


from backend.services.claim_lock import global_claim_lock  # noqa: E402

schedule_manager = ScheduleManager(lock=global_claim_lock)
