"""Frontend regression tests (Playwright, real browser).

A live uvicorn server is started against isolated temporary stores seeded with
XSS payloads, active/paused schedules and 10 tasks. Crawl workers are stubbed.

Run once beforehand:  python -m playwright install chromium
"""

import socket
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest

pytest.importorskip("playwright")
pytestmark = pytest.mark.e2e

XSS_NAME = '<img src=x onerror="window.__xss=1">Active <b>sched</b>'
XSS_URL = 'https://evil.example/<script>window.__xss=1</script>'
XSS_ERROR = '<img src=x onerror=window.__xss=1>boom'


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def live_server(tmp_path_factory):
    import uvicorn
    import backend.api.server as server
    from backend.services.claim_lock import global_claim_lock
    from backend.services.task_manager import TaskManager
    from backend.services.schedule_manager import ScheduleManager

    root = tmp_path_factory.mktemp("frontend")
    tm = TaskManager(root / "tasks.json", lock=global_claim_lock)
    sm = ScheduleManager(root / "schedules.json", lock=global_claim_lock, task_manager=tm)

    future = (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()
    s_active = sm.create({"name": XSS_NAME, "url": "https://active.example", "run_at": future})
    s_paused = sm.create({"name": "Paused One", "url": "https://paused.example", "run_at": future})
    s_idle = sm.create({"name": "Idle One", "url": "https://idle.example", "run_at": future})
    sm.toggle(s_paused["id"])

    ids = {}
    # 6 manual tasks (one with XSS url + error)
    for i in range(5):
        t = tm.create_task(f"https://manual{i}.example")
        tm.update_task(t, status="Completed", duration="00:10", pages_crawled=3)
    ids["xss"] = tm.create_task(XSS_URL)
    tm.update_task(ids["xss"], status="Failed", error=XSS_ERROR)
    # Scheduled tasks
    ids["active_run"] = tm.create_task("https://active.example", schedule_id=s_active["id"])
    tm.update_task(ids["active_run"], status="Running")
    ids["paused_old"] = tm.create_task("https://paused.example", schedule_id=s_paused["id"])
    tm.update_task(ids["paused_old"], status="Completed")
    ids["paused_run"] = tm.create_task("https://paused.example", schedule_id=s_paused["id"])
    tm.update_task(ids["paused_run"], status="Running")
    ids["orphan"] = tm.create_task("https://orphan.example", schedule_id="sched_gone")
    tm.update_task(ids["orphan"], status="Completed")
    assert len(tm.get_all_tasks()) == 10

    async def fake_worker(task_id, req):
        return None

    def offline_validate(url):
        from urllib.parse import urlparse
        value = (url or "").strip()
        parsed = urlparse(value)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("Only http and https URLs are allowed")
        return value

    mp = pytest.MonkeyPatch()
    mp.setattr(server, "task_manager", tm)
    mp.setattr(server, "schedule_manager", sm)
    mp.setattr(server, "_run_crawl_worker", fake_worker)
    mp.setattr(server, "validate_crawl_url", offline_validate)

    port = _free_port()
    config = uvicorn.Config(server.app, host="127.0.0.1", port=port, log_level="warning", lifespan="on")
    uv = uvicorn.Server(config)
    thread = threading.Thread(target=uv.run, daemon=True)
    thread.start()
    deadline = time.time() + 20
    while not uv.started and time.time() < deadline:
        time.sleep(0.1)
    assert uv.started, "uvicorn did not start"

    yield {
        "base": f"http://127.0.0.1:{port}",
        "ids": ids,
        "schedules": {"active": s_active, "paused": s_paused, "idle": s_idle},
    }

    uv.should_exit = True
    thread.join(timeout=15)
    mp.undo()


def _goto(page, url):
    page.goto(url, wait_until="domcontentloaded")


def _assert_no_xss(page):
    page.wait_for_timeout(500)  # let any injected <img onerror> fire
    assert page.evaluate("window.__xss") is None


def test_dashboard_5_rows_with_10_tasks_stats_10(page, live_server):
    _goto(page, live_server["base"] + "/dashboard")
    page.wait_for_function("document.querySelectorAll('#tasks-table-body tr').length > 0")
    page.wait_for_function("document.getElementById('stat-total-crawls').textContent.trim() === '10'")
    assert page.locator("#tasks-table-body tr").count() == 5
    assert page.locator("#stat-total-crawls").text_content().strip() == "10"
    _assert_no_xss(page)


def test_schedules_tab_counts_and_running_badges(page, live_server):
    _goto(page, live_server["base"] + "/schedules")
    page.wait_for_function("document.getElementById('count-all').textContent === '3'")
    assert page.locator("#count-active").text_content() == "2"
    assert page.locator("#count-paused").text_content() == "1"

    # Active tab: active schedule with running badge; idle without.
    page.click(".pill[data-filter='active']")
    rows = page.locator("#schedules-table-body tr")
    assert rows.count() == 2
    active_id = live_server["schedules"]["active"]["id"]
    idle_id = live_server["schedules"]["idle"]["id"]
    assert page.locator(f"tr[data-schedule-id='{active_id}'] .running-badge").count() == 1
    assert page.locator(f"tr[data-schedule-id='{idle_id}'] .running-badge").count() == 0
    assert "In progress" in page.locator(f"tr[data-schedule-id='{active_id}']").text_content()
    assert page.locator(f"tr[data-schedule-id='{active_id}'] .btn-run").is_disabled()

    # Paused tab: paused schedule keeps its running badge and stays here.
    page.click(".pill[data-filter='paused']")
    paused_id = live_server["schedules"]["paused"]["id"]
    assert rows.count() == 1
    assert page.locator(f"tr[data-schedule-id='{paused_id}'] .running-badge").count() == 1
    assert not page.locator(f"tr[data-schedule-id='{paused_id}'] .sched-toggle").is_checked()

    # Name rendered as literal text, not HTML.
    page.click(".pill[data-filter='all']")
    name_text = page.locator(f"tr[data-schedule-id='{active_id}'] .sched-name").text_content()
    assert name_text == XSS_NAME
    assert page.locator(f"tr[data-schedule-id='{active_id}'] .sched-name img").count() == 0
    _assert_no_xss(page)


def test_crawls_hides_paused_schedule_tasks(page, live_server):
    ids = live_server["ids"]
    _goto(page, live_server["base"] + "/crawls")
    page.wait_for_function("document.querySelectorAll('#crawls-table-body tr[data-task-id]').length > 0")
    shown = set(page.eval_on_selector_all(
        "#crawls-table-body tr[data-task-id]", "els => els.map(e => e.dataset.taskId)"))
    assert len(shown) == 8
    assert ids["paused_run"] not in shown
    assert ids["paused_old"] not in shown
    assert ids["active_run"] in shown
    assert ids["orphan"] in shown
    assert ids["xss"] in shown
    assert page.locator("#pill-all-count").text_content().strip() == "8"

    mode = page.locator(f"tr[data-task-id='{ids['active_run']}'] .sched-tag").text_content()
    assert mode == "scheduled"
    xss_row = page.locator(f"tr[data-task-id='{ids['xss']}']")
    assert XSS_ERROR in xss_row.text_content()
    assert xss_row.locator("img, script").count() == 0
    _assert_no_xss(page)


def test_xss_helpers_neutralise_payloads(page, live_server):
    _goto(page, live_server["base"] + "/reports")
    result = page.evaluate("""() => {
        const a = document.createElement('a');
        a.target = '_blank';
        setSafeLink(a, 'javascript:window.__xss=1', 'click');
        const ok = document.createElement('a');
        setSafeLink(ok, 'https://example.com/x', null);
        const div = document.createElement('div');
        div.innerHTML = escapeHtml('<script>window.__xss=1</script><img src=x onerror=window.__xss=1>');
        return {
            jsHref: a.getAttribute('href'),
            rel: a.rel,
            okHref: ok.getAttribute('href'),
            okText: ok.textContent,
            dataUrl: safeUrl('data:text/html,<script>1</script>'),
            injected: div.querySelectorAll('script, img').length,
            text: div.textContent,
        };
    }""")
    assert result["jsHref"] == "#"
    assert result["rel"] == "noopener noreferrer"
    assert result["okHref"] == "https://example.com/x"
    assert result["okText"] == "https://example.com/x"
    assert result["dataUrl"] == "#"
    assert result["injected"] == 0
    assert result["text"].startswith("<script>")
    _assert_no_xss(page)


def test_schedule_form_submits_ist_wall_clock(page, live_server):
    """The datetime-local value is sent verbatim as run_at_local (IST)."""
    _goto(page, live_server["base"] + "/schedules")
    page.wait_for_function("document.getElementById('count-all').textContent === '3'")
    page.click("#btn-open-modal")
    default_value = page.input_value("#sched-run-at")
    assert len(default_value) == 16 and default_value[10] == "T"

    target_day = (datetime.now(timezone(timedelta(hours=5, minutes=30))) + timedelta(days=2)).date()
    local = f"{target_day.isoformat()}T09:45"
    page.fill("#sched-name", "IST form")
    page.fill("#sched-url", "https://form.example")
    page.fill("#sched-run-at", local)
    with page.expect_response(lambda r: r.url.endswith("/api/schedules") and r.request.method == "POST") as resp_info:
        page.click("#btn-modal-save")
    resp = resp_info.value
    assert resp.status == 200, resp.text()
    body = resp.json()
    expected = datetime(target_day.year, target_day.month, target_day.day, 4, 15, tzinfo=timezone.utc)
    assert datetime.fromisoformat(body["run_at"]) == expected
    sent = resp.request.post_data_json
    assert sent["run_at_local"] == local
    assert sent["timezone"] == "Asia/Kolkata"


def test_invalid_url_shows_field_error_and_red_toast(page, live_server):
    dialogs = []
    page.on("dialog", lambda d: dialogs.append(d.message))

    _goto(page, live_server["base"] + "/dashboard")
    page.wait_for_selector("#url-input")

    # Enter an invalid URL that fails server-side URL validation
    page.fill("#url-input", "http://foo")
    # In live_server, monkeypatched offline_validate requires scheme in http/https and a valid hostname;
    # let's test with a value that triggers ValueError in offline_validate:
    page.evaluate("""() => {
        const input = document.getElementById('url-input');
        input.value = 'http://';  // triggers 'Only http and https URLs are allowed'
    }""")

    with page.expect_response(lambda r: r.url.endswith("/api/crawl") and r.request.method == "POST") as resp_info:
        page.click("#crawl-form button[type='submit']")

    resp = resp_info.value
    assert resp.status == 422
    assert "Only http and https URLs are allowed" in resp.text()

    # Assert field error is shown
    page.wait_for_selector(".field-error-msg")
    error_msg = page.locator(".field-error-msg").text_content()
    assert "Only http and https URLs are allowed" in error_msg
    assert page.locator("#url-input").get_attribute("aria-invalid") == "true"

    # Assert red toast is shown with server message
    page.wait_for_selector(".toast.toast-error")
    toast = page.locator(".toast.toast-error")
    assert "Only http and https URLs are allowed" in toast.text_content()
    assert toast.get_attribute("role") == "alert"

    # Assert no alert() dialog was shown
    assert len(dialogs) == 0


def test_toast_dismiss_and_api_error_helpers(page, live_server):
    _goto(page, live_server["base"] + "/dashboard")

    result = page.evaluate("""() => {
        const t1 = showToast('Success msg', 'success', 0);
        const t2 = toast('error', 'Error msg');
        const container = document.getElementById('toast-container');
        return {
            containerAriaLive: container ? container.getAttribute('aria-live') : null,
            t1HasClass: t1 ? t1.classList.contains('toast-success') : false,
            t2Role: t2 ? t2.getAttribute('role') : null,
        };
    }""")
    assert result["containerAriaLive"] == "polite"
    assert result["t1HasClass"] is True
    assert result["t2Role"] == "alert"

    # Close the toast
    page.click(".toast-success .toast-close")
    page.wait_for_timeout(350)
    assert page.locator(".toast.toast-success").count() == 0


def test_home_page_start_crawl_navigates_to_dashboard(page, live_server):
    errors = []
    page.on("pageerror", lambda err: errors.append(str(err)))
    _goto(page, live_server["base"] + "/")
    assert "CrawlMaster" in page.title()
    assert page.locator("#features").is_visible()
    scroll_info = page.evaluate("""() => {
        const s = getComputedStyle(document.body);
        return { overflowY: s.overflowY, scrollHeight: document.documentElement.scrollHeight, clientHeight: document.documentElement.clientHeight };
    }""")
    assert scroll_info["overflowY"] != "hidden"
    assert scroll_info["scrollHeight"] > scroll_info["clientHeight"]
    page.locator('a[href="/dashboard"]').first.click()
    page.wait_for_url(lambda url: url.endswith("/dashboard"))
    page.wait_for_selector("#url-input")
    assert errors == []


def test_api_fetch_redirects_on_401(page, live_server):
    _goto(page, live_server["base"] + "/dashboard")
    # Mock a 401 response for /api/tasks
    page.route("**/api/mock-401", lambda route: route.fulfill(
        status=401,
        content_type="application/json",
        body='{"detail":"Authentication required"}'
    ))

    # Calling apiFetch with a 401 response redirects to /login
    page.evaluate("""() => {
        apiFetch('/api/mock-401');
    }""")
    page.wait_for_url(lambda url: "/login" in url)
    assert "/login" in page.url
