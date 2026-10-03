"""ScheduleManager: atomic claim, rollback, automatic_dispatched, legacy, restart."""

import json
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from backend.services.claim_lock import global_claim_lock
from backend.services.exceptions import ScheduleConflictError, ScheduleNotFoundError


def _future(hours=1):
    return (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat()


def _make_due(sm, sid):
    past = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    sm.update_fields(sid, {"next_run_at": past})


def test_one_time_create_sets_contract_fields(stores):
    _, sm = stores
    s = sm.create({"url": "https://example.com", "run_at": _future()})
    assert s["frequency"] == "once"
    assert s["next_run_at"] == s["run_at"]
    assert s["automatic_dispatched"] is False
    assert sm.get_by_id(s["id"])["id"] == s["id"]
    assert sm.get_by_id("missing") is None


def test_update_fields_and_not_found(stores):
    _, sm = stores
    s = sm.create({"url": "https://example.com", "run_at": _future()})
    assert sm.update_fields(s["id"], {"name": "Renamed"})["name"] == "Renamed"
    with pytest.raises(ScheduleNotFoundError):
        sm.update_fields("missing", {"name": "x"})


def test_get_all_returns_list_and_dict_helper(stores):
    _, sm = stores
    s = sm.create({"url": "https://example.com", "run_at": _future()})
    assert isinstance(sm.get_all(), list)
    assert s["id"] in sm.get_all_dict()


def test_manual_claim_retains_schedule_and_consumes_automatic_run(stores):
    _, sm = stores
    s = sm.create({"url": "https://example.com", "run_at": _future()})
    claimed, previous = sm.atomic_claim(s["id"], "task-1", is_manual=True)
    assert claimed["next_run_at"] is None
    assert claimed["automatic_dispatched"] is True
    assert claimed["last_task_id"] == "task-1"
    assert claimed["last_run_status"] == "Running"
    assert previous["automatic_dispatched"] is False
    assert sm.get_by_id(s["id"]) is not None  # NOT deleted


def test_automatic_claim_rules(stores):
    _, sm = stores
    s = sm.create({"url": "https://example.com", "run_at": _future()})
    with pytest.raises(ScheduleConflictError, match="not due"):
        sm.atomic_claim(s["id"], "t", is_manual=False)

    _make_due(sm, s["id"])
    sm.toggle(s["id"])  # pause
    with pytest.raises(ScheduleConflictError, match="paused"):
        sm.atomic_claim(s["id"], "t", is_manual=False)
    sm.toggle(s["id"])  # resume

    claimed, _ = sm.atomic_claim(s["id"], "t-auto", is_manual=False)
    assert claimed["automatic_dispatched"] is True
    with pytest.raises(ScheduleConflictError, match="already automatically dispatched"):
        sm.atomic_claim(s["id"], "t2", is_manual=False)

    with pytest.raises(ScheduleNotFoundError):
        sm.atomic_claim("missing", "t", is_manual=True)


def test_automatic_dispatched_semantics_manual_allowed_after_auto(stores):
    tm, sm = stores
    s = sm.create({"url": "https://example.com", "run_at": _future()})
    _make_due(sm, s["id"])
    sm.atomic_claim(s["id"], "auto-task", is_manual=False)
    tm.create_task("https://example.com", schedule_id=s["id"], task_id="auto-task")
    # Active run blocks a manual run …
    with pytest.raises(ScheduleConflictError, match="active run"):
        sm.atomic_claim(s["id"], "manual-task", is_manual=True)
    # … once finished, manual Run Now is allowed again.
    tm.update_task("auto-task", status="Completed")
    claimed, _ = sm.atomic_claim(s["id"], "manual-task", is_manual=True)
    assert claimed["last_task_id"] == "manual-task"
    assert sm.get_due_schedules() == []


def test_rollback_restores_only_claim_fields(stores):
    _, sm = stores
    s = sm.create({"url": "https://example.com", "run_at": _future(), "name": "Keep"})
    claimed, previous = sm.atomic_claim(s["id"], "t", is_manual=True)
    sm.update_fields(s["id"], {"name": "Changed during run"})
    sm.rollback_claim(s["id"], previous)
    after = sm.get_by_id(s["id"])
    assert after["next_run_at"] == s["next_run_at"]
    assert after["automatic_dispatched"] is False
    assert after["last_task_id"] is None
    assert after["last_run_status"] is None
    assert after["name"] == "Changed during run"


def test_paused_or_dispatched_never_due(stores):
    _, sm = stores
    a = sm.create({"url": "https://a.example", "run_at": _future()})
    b = sm.create({"url": "https://b.example", "run_at": _future()})
    _make_due(sm, a["id"])
    _make_due(sm, b["id"])
    sm.toggle(a["id"])
    sm.update_fields(b["id"], {"automatic_dispatched": True})
    assert sm.get_due_schedules() == []
    assert sm.get_next_due_at() is None


def test_update_with_new_run_at_rearms_automatic_dispatch(stores):
    _, sm = stores
    s = sm.create({"url": "https://example.com", "run_at": _future()})
    sm.atomic_claim(s["id"], "t", is_manual=True)
    new_run = _future(5)
    updated = sm.update(s["id"], {"run_at": new_run})
    assert updated["automatic_dispatched"] is False
    assert updated["next_run_at"] is not None
    with pytest.raises(ValueError):
        sm.update(s["id"], {"run_at": (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()})


def test_legacy_preserved_not_converted(stores, tmp_path: Path):
    tm, sm = stores
    legacy = {
        "sched_legacy1": {
            "id": "sched_legacy1", "name": "Nightly", "url": "https://example.com",
            "enabled": True, "frequency": "daily", "cron_expr": "0 2 * * *",
            "config": {}, "created_at": "2024-01-01T00:00:00+00:00",
            "last_run_at": None, "last_run_status": None, "last_task_id": None,
            "next_run_at": "2000-01-01T00:00:00+00:00",
        },
        "sched_zero": {
            "id": "sched_zero", "name": "Placeholder", "url": "https://example.com",
            "enabled": True, "frequency": "custom", "cron_expr": "0",
            "config": {}, "created_at": "2024-01-02T00:00:00+00:00",
            "next_run_at": "2000-01-01T00:00:00+00:00",
        },
    }
    sm._save(legacy)
    sm.reconcile_on_startup()
    data = json.loads(sm.storage_file.read_text(encoding="utf-8"))

    nightly = data["sched_legacy1"]
    assert nightly["cron_expr"] == "0 2 * * *"      # preserved
    assert nightly["legacy_cron"] == "0 2 * * *"
    assert nightly["frequency"] == "daily"           # not silently converted
    assert nightly["enabled"] is False
    assert nightly["needs_migration"] is True
    assert nightly["next_run_at"] is None            # no silent now+1h
    assert data["sched_zero"]["needs_migration"] is True
    assert data["sched_zero"]["enabled"] is False

    assert sm.get_due_schedules() == []
    sm.update_fields("sched_legacy1", {"enabled": True, "next_run_at": "2000-01-01T00:00:00+00:00"})
    with pytest.raises(ScheduleConflictError):
        sm.atomic_claim("sched_legacy1", "t", is_manual=False)

    # Idempotent: a second startup does not rewrite or change anything.
    before = sm.storage_file.read_text(encoding="utf-8")
    sm.reconcile_on_startup()
    assert sm.storage_file.read_text(encoding="utf-8") == before


def test_restart_recovery_no_stuck_running(tmp_path: Path):
    from backend.services.task_manager import TaskManager
    from backend.services.schedule_manager import ScheduleManager

    tm = TaskManager(tmp_path / "tasks.json", lock=global_claim_lock)
    sm = ScheduleManager(tmp_path / "schedules.json", lock=global_claim_lock, task_manager=tm)
    a = sm.create({"url": "https://a.example", "run_at": _future()})
    b = sm.create({"url": "https://b.example", "run_at": _future()})
    sm.atomic_claim(a["id"], "task-a", is_manual=True)
    tm.create_task("https://a.example", schedule_id=a["id"], task_id="task-a")
    tm.update_task("task-a", status="Running")
    sm.atomic_claim(b["id"], "task-missing", is_manual=True)  # task never created

    # Simulate a process restart.
    tm2 = TaskManager(tmp_path / "tasks.json", lock=global_claim_lock)
    sm2 = ScheduleManager(tmp_path / "schedules.json", lock=global_claim_lock, task_manager=tm2)
    sm2.reconcile_on_startup()
    assert sm2.get_by_id(a["id"])["last_run_status"] == "Failed"
    assert sm2.get_by_id(b["id"])["last_run_status"] == "Failed"
    assert tm2.get_active_tasks_for_schedule(a["id"]) == []


def test_finalize_status_ignored_for_stale_task(stores):
    _, sm = stores
    s = sm.create({"url": "https://example.com", "run_at": _future()})
    sm.atomic_claim(s["id"], "current", is_manual=True)
    sm.update_last_run_status(s["id"], "Failed", task_id="old-task")
    assert sm.get_by_id(s["id"])["last_run_status"] == "Running"
    sm.update_last_run_status(s["id"], "Completed", task_id="current")
    assert sm.get_by_id(s["id"])["last_run_status"] == "Completed"


def test_concurrent_manual_claims_only_one_wins(stores):
    tm, sm = stores
    s = sm.create({"url": "https://example.com", "run_at": _future()})
    barrier = threading.Barrier(2)
    results = []

    def attempt(task_id):
        barrier.wait()
        with global_claim_lock:
            try:
                sm.atomic_claim(s["id"], task_id, is_manual=True)
                tm.create_task("https://example.com", schedule_id=s["id"], task_id=task_id)
                results.append("ok")
            except ScheduleConflictError:
                results.append("conflict")

    threads = [threading.Thread(target=attempt, args=(f"t{i}",)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == ["conflict", "ok"]
    assert len(tm.get_active_tasks_for_schedule(s["id"])) == 1
