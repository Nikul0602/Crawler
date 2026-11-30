"""Tests for structured crawl-runner error reporting."""

import logging

from backend.core.models import ErrorCode
from backend.services.crawl_runner import _error_code, _error_detail
from backend.services.task_manager import TaskManager


def test_error_codes_classify_expected_failures():
    assert _error_code(ValueError("Hostname resolves to a private or reserved address")) is ErrorCode.SSRF_BLOCKED
    assert _error_code(TimeoutError("request timeout")) is ErrorCode.TIMEOUT
    assert _error_code(RuntimeError("All stages exhausted")) is ErrorCode.ALL_STAGES_FAILED
    assert _error_code(RuntimeError("unexpected failure")) is ErrorCode.INTERNAL


def test_error_detail_is_truncated_and_does_not_expose_full_trace(caplog):
    try:
        raise RuntimeError("secret traceback detail")
    except RuntimeError as exc:
        with caplog.at_level(logging.ERROR):
            detail = _error_detail(exc)

    assert "RuntimeError: secret traceback detail" in detail
    assert "traceback_id=" in detail
    assert "Traceback (most recent call last)" not in detail


def test_new_tasks_initialize_structured_error_fields(tmp_path):
    manager = TaskManager(tmp_path / "tasks.json")
    task_id = manager.create_task("https://example.com")
    task = manager.get_task(task_id)

    assert task["error_code"] is None
    assert task["error_detail"] is None
