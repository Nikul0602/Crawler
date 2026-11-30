"""Pytest bootstrap for the repository source layout."""

import os
import sys
import shutil
import uuid
from pathlib import Path
import pytest


PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# Redirect ALL runtime JSON state (tasks/schedules/settings/checkpoints) to a
# throw-away directory BEFORE any backend module is imported, so importing the
# manager singletons can never read or rewrite the developer's real data/.
_SESSION_DATA_DIR = PROJECT_ROOT / "tests" / ".pytest_tmp" / f"session_{uuid.uuid4().hex}"
_SESSION_DATA_DIR.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("CRAWLMASTER_DATA_DIR", str(_SESSION_DATA_DIR))


def pytest_sessionfinish(session, exitstatus):
    shutil.rmtree(_SESSION_DATA_DIR, ignore_errors=True)


def pytest_collection_modifyitems(config, items):
    """Run Playwright (browser) tests last.

    pytest-playwright keeps a session-scoped sync event loop running in the
    main thread once the browser starts, which breaks pytest-asyncio tests
    collected after it ("Cannot run the event loop while another loop is
    running").
    """
    items.sort(key=lambda item: "test_frontend_xss" in item.nodeid)


@pytest.fixture(autouse=True)
def default_no_auth(monkeypatch):
    """Ensure tests run in unauthenticated mode by default unless a test sets CRAWLMASTER_TOKEN."""
    monkeypatch.delenv("CRAWLMASTER_TOKEN", raising=False)



@pytest.fixture
def tmp_path():
    """Use a workspace-local temp directory on restricted Windows setups."""
    root = PROJECT_ROOT / "tests" / ".pytest_tmp"
    path = root / uuid.uuid4().hex
    path.mkdir(parents=True, exist_ok=True)
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


@pytest.fixture
def stores(tmp_path):
    """Isolated TaskManager + ScheduleManager sharing the global claim lock."""
    from backend.services.claim_lock import global_claim_lock
    from backend.services.task_manager import TaskManager
    from backend.services.schedule_manager import ScheduleManager

    tm = TaskManager(tmp_path / "tasks.json", lock=global_claim_lock)
    sm = ScheduleManager(tmp_path / "schedules.json", lock=global_claim_lock, task_manager=tm)
    return tm, sm


@pytest.fixture
def api(monkeypatch, stores):
    """Patch the API module to use isolated stores and a no-op crawl worker.

    The fake worker never finishes on its own, so tasks stay ``Queued`` and
    remain "active" for has_active_run / 409 assertions.
    """
    import backend.api.server as server

    tm, sm = stores
    started: list[str] = []

    async def fake_worker(task_id, req):
        started.append(task_id)

    def offline_validate(url):
        from urllib.parse import urlparse
        value = (url or "").strip()
        parsed = urlparse(value)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("Only http and https URLs are allowed")
        return value

    monkeypatch.setattr(server, "task_manager", tm)
    monkeypatch.setattr(server, "schedule_manager", sm)
    monkeypatch.setattr(server, "_run_crawl_worker", fake_worker)
    monkeypatch.setattr(server, "validate_crawl_url", offline_validate)
    return server, tm, sm, started
