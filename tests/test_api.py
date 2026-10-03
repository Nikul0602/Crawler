"""API: enrichment, Run Now claim/409, visibility rule, IST conversion, scheduler."""

import asyncio
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

IST = timezone(timedelta(hours=5, minutes=30))


def _future_utc(hours=1):
    return (datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat()


def _future_ist_local(days=2, hh=10, mm=30):
    d = (datetime.now(IST) + timedelta(days=days)).date()
    return f"{d.isoformat()}T{hh:02d}:{mm:02d}", d


def crawls_visible(task):
    """Mirror of the strict frontend rule in crawls.html."""
    return (not task.get("schedule_id")
            or task.get("schedule_enabled") is True
            or task.get("schedule_state") == "orphaned")


@pytest.fixture
def client(api):
    server, *_ = api
    return TestClient(server.app)


def test_has_active_run_independent_of_enabled(api, client):
    server, tm, sm, _ = api
    active = sm.create({"url": "https://a.example", "run_at": _future_utc()})
    paused = sm.create({"url": "https://b.example", "run_at": _future_utc()})
    idle = sm.create({"url": "https://c.example", "run_at": _future_utc()})
    sm.toggle(paused["id"])
    tm.create_task("https://a.example", schedule_id=active["id"])
    t = tm.create_task("https://b.example", schedule_id=paused["id"])
    tm.update_task(t, status="Running")

    data = {s["id"]: s for s in client.get("/api/schedules").json()}
    assert data[active["id"]]["has_active_run"] is True
    assert data[paused["id"]]["has_active_run"] is True
    assert data[paused["id"]]["enabled"] is False  # stays in Paused tab
    assert data[idle["id"]]["has_active_run"] is False


def test_task_enrichment_orphaned_manual(api, client):
    server, tm, sm, _ = api
    active = sm.create({"url": "https://a.example", "run_at": _future_utc()})
    paused = sm.create({"url": "https://b.example", "run_at": _future_utc()})
    sm.toggle(paused["id"])
    manual = tm.create_task("https://m.example")
    t_active = tm.create_task("https://a.example", schedule_id=active["id"])
    t_paused = tm.create_task("https://b.example", schedule_id=paused["id"])
    t_orphan = tm.create_task("https://o.example", schedule_id="sched_deleted")

    tasks = {t["id"]: t for t in client.get("/api/tasks").json()}
    assert tasks[manual]["schedule_state"] == "manual"
    assert tasks[manual]["schedule_enabled"] is None
    assert tasks[manual]["schedule_exists"] is False
    assert tasks[t_active]["schedule_state"] == "active"
    assert tasks[t_active]["schedule_enabled"] is True
    assert tasks[t_active]["schedule_exists"] is True
    assert tasks[t_paused]["schedule_state"] == "paused"
    assert tasks[t_paused]["schedule_enabled"] is False
    assert tasks[t_orphan]["schedule_state"] == "orphaned"
    assert tasks[t_orphan]["schedule_exists"] is False
    # Enrichment is not persisted into storage.
    assert "schedule_state" not in tm.tasks[manual]


def test_tasks_limit_is_optional_and_applied_after_enrichment(api, client):
    server, tm, sm, _ = api
    for i in range(4):
        tm.create_task(f"https://task-{i}.example")

    all_tasks = client.get("/api/tasks")
    limited = client.get("/api/tasks?limit=2")
    assert all_tasks.status_code == 200
    assert limited.status_code == 200
    assert len(all_tasks.json()) == 4
    assert len(limited.json()) == 2
    assert all("schedule_state" in task for task in limited.json())
    assert client.get("/api/tasks?limit=0").status_code == 422


def test_paused_hides_from_crawls_strict(api, client):
    server, tm, sm, _ = api
    s = sm.create({"url": "https://a.example", "run_at": _future_utc()})
    old = tm.create_task("https://a.example", schedule_id=s["id"])
    tm.update_task(old, status="Completed")
    manual = tm.create_task("https://m.example")

    def visible_ids():
        return {t["id"] for t in client.get("/api/tasks").json() if crawls_visible(t)}

    assert visible_ids() == {old, manual}
    client.post(f"/api/schedules/{s['id']}/toggle")           # pause
    assert visible_ids() == {manual}
    client.post(f"/api/schedules/{s['id']}/toggle")           # resume
    assert visible_ids() == {old, manual}
    client.delete(f"/api/schedules/{s['id']}")                # orphaned -> visible
    assert visible_ids() == {old, manual}


def test_run_now_retains_schedule(api, client):
    server, tm, sm, started = api
    s = sm.create({"url": "https://example.com", "run_at": _future_utc()})
    res = client.post(f"/api/schedules/{s['id']}/run-now")
    assert res.status_code == 200, res.text
    task_id = res.json()["task_id"]

    after = sm.get_by_id(s["id"])
    assert after is not None                      # not deleted
    assert after["next_run_at"] is None
    assert after["automatic_dispatched"] is True
    assert after["last_task_id"] == task_id
    task = tm.get_task(task_id)
    assert task["schedule_id"] == s["id"]
    assert task["status"] == "Queued"
    assert started == [task_id]

    listed = {x["id"]: x for x in client.get("/api/schedules").json()}
    assert listed[s["id"]]["has_active_run"] is True
    tasks = {t["id"]: t for t in client.get("/api/tasks").json()}
    assert crawls_visible(tasks[task_id])


def test_run_now_on_paused_schedule_hidden_from_crawls_but_running(api, client):
    server, tm, sm, _ = api
    s = sm.create({"url": "https://example.com", "run_at": _future_utc()})
    sm.toggle(s["id"])
    res = client.post(f"/api/schedules/{s['id']}/run-now")
    assert res.status_code == 200
    listed = {x["id"]: x for x in client.get("/api/schedules").json()}
    assert listed[s["id"]]["enabled"] is False
    assert listed[s["id"]]["has_active_run"] is True
    task = next(t for t in client.get("/api/tasks").json() if t["id"] == res.json()["task_id"])
    assert not crawls_visible(task)


def test_duplicate_run_now_409_no_orphan(api, client):
    server, tm, sm, _ = api
    s = sm.create({"url": "https://example.com", "run_at": _future_utc()})
    barrier = threading.Barrier(2)
    codes = []

    def hit():
        barrier.wait()
        codes.append(client.post(f"/api/schedules/{s['id']}/run-now").status_code)

    threads = [threading.Thread(target=hit) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(codes) == [200, 409]
    owned = [t for t in tm.get_all_tasks() if t.get("schedule_id") == s["id"]]
    assert len(owned) == 1  # no orphan task from the losing request

    third = client.post(f"/api/schedules/{s['id']}/run-now")
    assert third.status_code == 409
    assert "active run" in third.json()["detail"]


def test_run_now_errors(api, client):
    server, tm, sm, _ = api
    assert client.post("/api/schedules/missing/run-now").status_code == 404
    bad = sm.create({"url": "https://example.com", "run_at": _future_utc()})
    sm.update_fields(bad["id"], {"url": "ftp://not-allowed"})
    assert client.post(f"/api/schedules/{bad['id']}/run-now").status_code == 422
    assert tm.get_all_tasks() == []
    assert sm.get_by_id(bad["id"])["last_task_id"] is None


def test_run_now_rolls_back_when_task_creation_fails(api, client, monkeypatch):
    server, tm, sm, started = api
    s = sm.create({"url": "https://example.com", "run_at": _future_utc()})

    def boom(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(tm, "create_task", boom)
    res = client.post(f"/api/schedules/{s['id']}/run-now")
    assert res.status_code == 500
    after = sm.get_by_id(s["id"])
    assert after["next_run_at"] == s["next_run_at"]
    assert after["automatic_dispatched"] is False
    assert after["last_task_id"] is None
    assert started == []


def test_scheduler_run_now_race_global_lock(api, client):
    server, tm, sm, _ = api
    s = sm.create({"url": "https://example.com", "run_at": _future_utc()})
    sm.update_fields(s["id"], {"next_run_at": (datetime.now(timezone.utc) - timedelta(seconds=5)).isoformat()})
    barrier = threading.Barrier(2)
    outcome = {}

    def scheduler_side():
        barrier.wait()
        outcome["dispatches"] = server.scheduler._dispatch_due()

    def api_side():
        barrier.wait()
        outcome["status"] = client.post(f"/api/schedules/{s['id']}/run-now").status_code

    threads = [threading.Thread(target=scheduler_side), threading.Thread(target=api_side)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    owned = [t for t in tm.get_all_tasks() if t.get("schedule_id") == s["id"]]
    assert len(owned) == 1
    assert (len(outcome["dispatches"]) == 1) != (outcome["status"] == 200)
    assert sm.get_by_id(s["id"])["automatic_dispatched"] is True


def test_automatic_dispatch_uses_schedule_after_concurrent_edit(api, monkeypatch):
    server, tm, sm, _ = api
    s = sm.create({
        "url": "https://old.example",
        "run_at": _future_utc(),
        "config": {"max_pages": 3},
    })
    sm.update_fields(s["id"], {
        "next_run_at": (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(),
    })
    original_claim = sm.atomic_claim

    def edit_before_claim(schedule_id, task_id, is_manual):
        sm.update_fields(schedule_id, {
            "url": "https://new.example",
            "config": {"max_pages": 17},
        })
        return original_claim(schedule_id, task_id, is_manual)

    monkeypatch.setattr(sm, "atomic_claim", edit_before_claim)
    dispatches = server.scheduler._dispatch_due()
    assert len(dispatches) == 1
    task = tm.get_task(dispatches[0]["task_id"])
    assert task["url"] == "https://new.example"
    assert task["request_config"]["max_pages"] == 17


def test_run_now_uses_claimed_schedule_after_concurrent_edit(api, client, monkeypatch):
    server, tm, sm, _ = api
    s = sm.create({
        "url": "https://old.example",
        "run_at": _future_utc(),
        "config": {"max_pages": 3},
    })
    original_claim = sm.atomic_claim

    def edit_before_claim(schedule_id, task_id, is_manual):
        sm.update_fields(schedule_id, {
            "url": "https://new.example",
            "config": {"max_pages": 19},
        })
        return original_claim(schedule_id, task_id, is_manual)

    monkeypatch.setattr(sm, "atomic_claim", edit_before_claim)
    response = client.post(f"/api/schedules/{s['id']}/run-now")
    assert response.status_code == 200, response.text
    task = tm.get_task(response.json()["task_id"])
    assert task["url"] == "https://new.example"
    assert task["request_config"]["max_pages"] == 19


def test_ist_to_utc_conversion_strict_validation(api, client):
    server, tm, sm, _ = api
    local, day = _future_ist_local(hh=10, mm=30)
    res = client.post("/api/schedules", json={
        "name": "IST", "url": "https://example.com",
        "run_at_local": local, "timezone": "Asia/Kolkata",
        "request_config": {"max_pages": 7},
    })
    assert res.status_code == 200, res.text
    body = res.json()
    expected = datetime(day.year, day.month, day.day, 5, 0, tzinfo=timezone.utc)
    assert datetime.fromisoformat(body["run_at"]) == expected
    assert datetime.fromisoformat(body["next_run_at"]) == expected
    assert body["timezone"] == "Asia/Kolkata"
    assert body["config"]["max_pages"] == 7          # request_config -> config
    assert body["frequency"] == "once"
    assert body["automatic_dispatched"] is False

    for bad in (local + "Z", local + "+05:30", local + "-01:00", local + ":00", "2030-13-40T10:30", "tomorrow"):
        r = client.post("/api/schedules", json={"url": "https://example.com", "run_at_local": bad})
        assert r.status_code in (400, 422), bad
    r = client.post("/api/schedules", json={"url": "https://example.com", "run_at_local": local, "timezone": "UTC"})
    assert r.status_code == 422
    past = (datetime.now(IST) - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M")
    r = client.post("/api/schedules", json={"url": "https://example.com", "run_at_local": past})
    assert r.status_code == 400
    assert len(sm.get_all()) == 1


def test_update_converts_ist_and_rearms(api, client):
    server, tm, sm, _ = api
    s = sm.create({"url": "https://example.com", "run_at": _future_utc()})
    client.post(f"/api/schedules/{s['id']}/run-now")
    tm.update_task(sm.get_by_id(s["id"])["last_task_id"], status="Completed")
    local, day = _future_ist_local(days=3, hh=0, mm=15)
    res = client.put(f"/api/schedules/{s['id']}", json={"run_at_local": local, "timezone": "Asia/Kolkata"})
    assert res.status_code == 200, res.text
    body = res.json()
    expected = datetime(day.year, day.month, day.day, 0, 15, tzinfo=IST).astimezone(timezone.utc)
    assert datetime.fromisoformat(body["next_run_at"]) == expected
    assert body["automatic_dispatched"] is False
    assert client.put("/api/schedules/missing", json={"name": "x"}).status_code == 404


def test_delete_schedule_with_active_run(api, client):
    server, tm, sm, _ = api
    s = sm.create({"url": "https://example.com", "run_at": _future_utc()})
    client.post(f"/api/schedules/{s['id']}/run-now")
    assert client.delete(f"/api/schedules/{s['id']}").status_code == 409
    res = client.delete(f"/api/schedules/{s['id']}?cancel_active=true")
    assert res.status_code == 202
    assert sm.get_by_id(s["id"]) is None
    assert client.delete(f"/api/schedules/{s['id']}").status_code == 404


def test_scheduler_loop_dispatches_on_wake_and_shuts_down_immediately(api):
    server, tm, sm, started = api

    async def scenario():
        sched = server.Scheduler()
        sched.reset_for_startup(asyncio.get_running_loop())
        loop_task = asyncio.create_task(sched.loop())
        await asyncio.sleep(0.2)  # loop is now sleeping (nothing eligible)

        s = sm.create({"url": "https://example.com", "run_at": _future_utc()})
        sm.update_fields(s["id"], {"next_run_at": (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat()})
        sched.notify_change()
        for _ in range(50):
            if started:
                break
            await asyncio.sleep(0.1)

        t0 = time.monotonic()
        await sched.shutdown()
        await asyncio.wait_for(loop_task, timeout=3)
        return s, time.monotonic() - t0

    s, shutdown_secs = asyncio.run(scenario())
    assert len(started) == 1
    assert tm.get_task(started[0])["schedule_id"] == s["id"]
    assert sm.get_by_id(s["id"])["automatic_dispatched"] is True
    assert shutdown_secs < 2.0


def test_scheduler_dispatches_future_schedule_near_requested_deadline(api):
    server, tm, sm, started = api
    run_at = datetime.now(timezone.utc) + timedelta(seconds=1.0)
    schedule = sm.create({"url": "https://example.com", "run_at": run_at.isoformat()})

    async def scenario():
        sched = server.Scheduler()
        sched.reset_for_startup(asyncio.get_running_loop())
        loop_task = asyncio.create_task(sched.loop())
        started_at = time.monotonic()
        try:
            while not started and time.monotonic() - started_at < 5.0:
                await asyncio.sleep(0.05)
            return time.monotonic() - started_at
        finally:
            await sched.shutdown()
            await asyncio.wait_for(loop_task, timeout=3)

    elapsed = asyncio.run(scenario())
    assert started, "scheduler did not dispatch the future schedule"
    assert tm.get_task(started[0])["schedule_id"] == schedule["id"]
    assert 0.5 <= elapsed <= 5.0


def test_scheduler_invalid_url_does_not_loop(api):
    server, tm, sm, _ = api
    s = sm.create({"url": "https://example.com", "run_at": _future_utc()})
    sm.update_fields(s["id"], {
        "url": "ftp://bad",
        "next_run_at": (datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(),
    })
    assert server.scheduler._dispatch_due() == []
    after = sm.get_by_id(s["id"])
    assert after["last_run_status"] == "Invalid URL"
    assert after["automatic_dispatched"] is True
    assert sm.get_next_due_at() is None
    assert tm.get_all_tasks() == []
