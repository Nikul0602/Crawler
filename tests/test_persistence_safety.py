"""Phase 2 persistence safety tests."""

import json
from datetime import datetime, timedelta

from backend.crawler.checkpoint import CrawlCheckpoint
from backend.paths import cli_checkpoint_file
from backend.services.storage import read_json_safe, write_json_atomic
from backend.services.task_manager import TaskManager


def test_progress_updates_are_debounced(tmp_path, monkeypatch):
    import backend.services.task_manager as task_manager_module

    # Simulate a freshly booted runner where time.monotonic() < progress_write_interval.
    monkeypatch.setattr(task_manager_module.time, "monotonic", lambda: 10.0)
    manager = TaskManager(tmp_path / "tasks.json")
    task_id = manager.create_task("https://example.com")
    writes = 0
    original = manager._save_tasks

    def counted_save():
        nonlocal writes
        writes += 1
        original()

    manager._save_tasks = counted_save
    manager.progress_write_interval = 60
    manager.update_task(task_id, progress=10, pages_crawled=1)
    manager.update_task(task_id, progress=20, pages_crawled=2)
    manager.update_task(task_id, progress=30, pages_crawled=3)
    assert writes == 1
    assert manager.get_task(task_id)["progress"] == 30
    manager.update_task(task_id, status="Completed")
    assert writes == 2


def test_cleanup_removes_old_terminal_tasks_but_keeps_active(tmp_path):
    manager = TaskManager(tmp_path / "tasks.json")
    old = manager.create_task("https://old.example")
    active = manager.create_task("https://active.example")
    manager.update_task(old, status="Completed", completed_at=(datetime.now() - timedelta(days=40)).isoformat())
    assert manager.cleanup(retention_days=30, retention_max=500) == 1
    assert manager.get_task(old) is None
    assert manager.get_task(active) is not None


def test_report_manager_skips_empty_directories(tmp_path, monkeypatch):
    import backend.services.report_manager as report_manager_module
    from backend.services.report_manager import ReportManager

    output_dir = tmp_path / "output"
    (output_dir / "empty.example").mkdir(parents=True)
    real_dir = output_dir / "real.example"
    real_dir.mkdir(parents=True)
    (real_dir / "summary.json").write_text(
        json.dumps({"domain": "real.example", "total_pages_crawled": 2, "crawl_finished": "2026-12-26T00:00:00"}),
        encoding="utf-8",
    )
    monkeypatch.setattr(report_manager_module, "OUTPUT_DIR", output_dir)

    summaries = ReportManager().get_all_summaries()
    assert [s["domain"] for s in summaries] == ["real.example"]


def test_corrupt_json_is_preserved(tmp_path):
    path = tmp_path / "tasks.json"
    path.write_text("{not valid json", encoding="utf-8")
    assert read_json_safe(path, {}) == {}
    assert list(tmp_path.glob("tasks.json.corrupt-*"))


def test_atomic_write_keeps_backup(tmp_path):
    path = tmp_path / "settings.json"
    write_json_atomic(path, {"version": 1})
    write_json_atomic(path, {"version": 2})
    assert json.loads(path.read_text(encoding="utf-8"))["version"] == 2
    assert json.loads(path.with_name("settings.json.bak").read_text(encoding="utf-8"))["version"] == 1


def test_checkpoint_corruption_is_preserved(tmp_path):
    path = tmp_path / "checkpoint.json"
    path.write_text("broken", encoding="utf-8")
    assert CrawlCheckpoint(path).load() is None
    assert list(tmp_path.glob("checkpoint.json.corrupt-*"))


def test_cli_checkpoint_is_per_domain():
    assert cli_checkpoint_file("example.com").name == "cli_example.com.json"
