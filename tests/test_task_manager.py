"""TaskManager: task-ID handling, dictionary storage, rollback safety."""

import json
from pathlib import Path

import pytest

from backend.services.task_manager import TaskManager


def test_create_task_returns_str_and_accepts_task_id_and_config(tmp_path: Path):
    tm = TaskManager(tmp_path / "tasks.json")
    tid = tm.create_task("https://example.com", request_config={"max_pages": 3}, task_id="fixed-id")
    assert tid == "fixed-id"
    assert isinstance(tid, str)
    task = tm.get_task(tid)
    assert task["status"] == "Queued"
    assert task["request_config"] == {"max_pages": 3}

    generated = tm.create_task("https://example.com")
    assert isinstance(generated, str) and generated != "fixed-id"


def test_duplicate_task_id_is_rejected(tmp_path: Path):
    tm = TaskManager(tmp_path / "tasks.json")
    tm.create_task("https://example.com", task_id="dup")
    with pytest.raises(ValueError):
        tm.create_task("https://example.com", task_id="dup")


def test_storage_stays_a_dictionary_keyed_by_task_id(tmp_path: Path):
    path = tmp_path / "tasks.json"
    tm = TaskManager(path)
    tid = tm.create_task("https://example.com")
    on_disk = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(on_disk, dict)
    assert list(on_disk.keys()) == [tid]


def test_delete_refuses_active_tasks_and_removes_queued(tmp_path: Path):
    tm = TaskManager(tmp_path / "tasks.json")
    running = tm.create_task("https://a.example")
    tm.update_task(running, status="Running")
    stopping = tm.create_task("https://b.example")
    tm.update_task(stopping, status="CancellationRequested")
    queued = tm.create_task("https://c.example")

    assert tm.delete_task(running) is False
    assert tm.delete_task(stopping) is False
    assert tm.delete_task(queued) is True  # rollback path removes only a fresh Queued task
    assert tm.get_task(queued) is None
    assert tm.delete_task("missing") is False


def test_reads_return_copies_so_enrichment_is_never_persisted(tmp_path: Path):
    path = tmp_path / "tasks.json"
    tm = TaskManager(path)
    tid = tm.create_task("https://example.com")

    for task in tm.get_all_tasks():
        task["schedule_state"] = "manual"
    tm.get_task(tid)["status"] = "Hacked"
    tm.update_task(tid, progress=10)  # forces a save

    on_disk = json.loads(path.read_text(encoding="utf-8"))[tid]
    assert "schedule_state" not in on_disk
    assert on_disk["status"] == "Queued"


def test_restart_cleans_zombies_including_cancellation_requested(tmp_path: Path):
    path = tmp_path / "tasks.json"
    tm = TaskManager(path)
    a = tm.create_task("https://a.example")
    b = tm.create_task("https://b.example")
    c = tm.create_task("https://c.example")
    tm.update_task(a, status="Running")
    tm.update_task(c, status="CancellationRequested")

    restarted = TaskManager(path)
    assert restarted.get_task(a)["status"] == "Failed"
    assert restarted.get_task(b)["status"] == "Failed"  # was Queued
    assert restarted.get_task(c)["status"] == "Cancelled"
    assert restarted.get_active_schedule_ids() == set()


def test_get_all_tasks_sorted_newest_first(tmp_path: Path):
    tm = TaskManager(tmp_path / "tasks.json")
    first = tm.create_task("https://a.example")
    second = tm.create_task("https://b.example")
    tm.update_task(first, started_at="2020-01-01T00:00:00")
    tm.update_task(second, started_at="2021-01-01T00:00:00")
    assert [t["id"] for t in tm.get_all_tasks()] == [second, first]
