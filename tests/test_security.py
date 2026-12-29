"""Phase 1 security regression tests."""

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.api import app as app_module
from backend.api.auth import SESSION_COOKIE
from backend.api.server import WriteRateLimiter
from backend.core.net import safe_url
from backend.discovery.sitemap_parser import SitemapParser


def test_security_headers_are_present(api):
    server, *_ = api
    response = TestClient(server.app).get("/api/tasks")
    assert response.status_code == 200
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["x-content-type-options"] == "nosniff"
    csp = response.headers["content-security-policy-report-only"]
    assert "default-src 'self'" in csp
    assert "https://fonts.googleapis.com" in csp
    assert "font-src 'self' https://fonts.gstatic.com" in csp


def test_token_auth_accepts_bearer_and_opaque_cookie(api, monkeypatch):
    server, *_ = api
    monkeypatch.setenv("CRAWLMASTER_TOKEN", "test-token")
    client = TestClient(server.app)

    assert client.get("/api/tasks").status_code == 401
    assert client.get(
        "/api/tasks", headers={"Authorization": "Bearer test-token"}
    ).status_code == 200

    login = client.post("/api/auth/login", json={"token": "test-token"})
    assert login.status_code == 200
    cookie = login.cookies.get(SESSION_COOKIE)
    assert cookie and cookie != "test-token"
    assert "httponly" in login.headers["set-cookie"].lower()
    # Session cookie must not be accepted as a Bearer credential.
    assert TestClient(server.app).get(
        "/api/tasks", headers={"Authorization": f"Bearer {cookie}"}
    ).status_code == 401
    # Raw token must not be accepted as a session cookie.
    raw_cookie_client = TestClient(server.app)
    raw_cookie_client.cookies.set(SESSION_COOKIE, "test-token")
    assert raw_cookie_client.get("/api/tasks").status_code == 401
    # Valid session cookie authenticates until the token rotates.
    assert client.get("/api/tasks").status_code == 200
    monkeypatch.setenv("CRAWLMASTER_TOKEN", "rotated-token")
    assert client.get("/api/tasks").status_code == 401


def test_login_cookie_sets_secure_on_https(api, monkeypatch):
    server, *_ = api
    monkeypatch.setenv("CRAWLMASTER_TOKEN", "test-token")
    monkeypatch.delenv("CRAWLMASTER_COOKIE_SECURE", raising=False)
    client = TestClient(server.app)

    res = client.post(
        "/api/auth/login",
        json={"token": "test-token"},
        headers={"X-Forwarded-Proto": "https"},
    )
    assert res.status_code == 200
    assert "; secure" in res.headers["set-cookie"].lower()


def test_wrong_token_is_rejected(api, monkeypatch):
    server, *_ = api
    monkeypatch.setenv("CRAWLMASTER_TOKEN", "test-token")
    response = TestClient(server.app).post(
        "/api/auth/login", json={"token": "wrong-token"}
    )
    assert response.status_code == 401


def test_login_endpoint_is_rate_limited(api, monkeypatch):
    server, *_ = api
    monkeypatch.setenv("CRAWLMASTER_TOKEN", "test-token")
    monkeypatch.setattr(
        app_module, "_login_rate_limiter", WriteRateLimiter(limit=2, window_seconds=60)
    )
    client = TestClient(server.app)
    assert client.post("/api/auth/login", json={"token": "bad-1"}).status_code == 401
    assert client.post("/api/auth/login", json={"token": "bad-2"}).status_code == 401
    assert client.post("/api/auth/login", json={"token": "test-token"}).status_code == 429


def test_write_rate_limiter_caps_one_client():
    limiter = WriteRateLimiter(limit=2, window_seconds=60)
    assert limiter.allow("127.0.0.1")
    assert limiter.allow("127.0.0.1")
    assert not limiter.allow("127.0.0.1")
    assert limiter.allow("127.0.0.2")


def test_clear_task_checkpoint_rejects_traversal(api, monkeypatch, tmp_path):
    server, *_ = api
    checkpoints = tmp_path / "checkpoints"
    checkpoints.mkdir()
    outside = tmp_path / "secret.json"
    outside.write_text("{}", encoding="utf-8")
    valid = checkpoints / "cli_example.com.json"
    valid.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(server, "CHECKPOINTS_DIR", checkpoints)
    client = TestClient(server.app)

    for bad_id in ("..%5Csecret", "..", ".hidden", "a..b"):
        res = client.delete(f"/api/system/checkpoints/{bad_id}")
        assert res.status_code in {404, 422}, (bad_id, res.status_code)
    assert outside.exists()

    ok = client.delete("/api/system/checkpoints/cli_example.com")
    assert ok.status_code == 200
    assert ok.json() == {"success": True}
    assert not valid.exists()


@pytest.mark.asyncio
async def test_sitemap_parser_blocks_private_redirect(monkeypatch):
    def fake_getaddrinfo(host, port, type=None):
        return [(2, 1, 6, "", ("93.184.216.34", 443))]

    monkeypatch.setattr(safe_url.socket, "getaddrinfo", fake_getaddrinfo)
    seen_urls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        if request.url.host == "example.test":
            return httpx.Response(302, headers={"Location": "http://127.0.0.1/secret.xml"})
        raise AssertionError(f"Unsafe redirect target was fetched: {request.url}")

    parser = SitemapParser("https://example.test", timeout=5)
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), follow_redirects=False
    ) as client:
        await parser._fetch_and_parse(client, "https://example.test/sitemap.xml")

    assert seen_urls == ["https://example.test/sitemap.xml"]


def test_dns_resolution_rejects_private_rebinding_result(monkeypatch):
    def fake_getaddrinfo(*args, **kwargs):
        return [
            (2, 1, 6, "", ("93.184.216.34", 443)),
            (2, 1, 6, "", ("127.0.0.1", 443)),
        ]

    monkeypatch.setattr(safe_url.socket, "getaddrinfo", fake_getaddrinfo)
    try:
        safe_url.validate_public_url("https://example.test/")
    except ValueError as exc:
        assert "private" in str(exc)
    else:
        raise AssertionError("private DNS result was accepted")


def test_home_page_is_public_and_dashboard_requires_auth(api, monkeypatch):
    server, *_ = api
    monkeypatch.setenv("CRAWLMASTER_TOKEN", "test-token")
    client = TestClient(server.app)

    home = client.get("/", follow_redirects=False)
    assert home.status_code == 200
    assert "Start Crawl" in home.text

    dashboard = client.get("/dashboard", follow_redirects=False)
    assert dashboard.status_code == 307
    assert dashboard.headers["location"] == "/login"


def test_read_only_demo_mode_allows_reads_and_blocks_mutations(api, monkeypatch):
    server, *_ = api
    monkeypatch.setenv("CRAWLMASTER_TOKEN", "demo-secret")
    monkeypatch.setenv("CRAWLMASTER_DEMO_MODE", "1")
    client = TestClient(server.app)

    status = client.get("/api/auth/status")
    assert status.status_code == 200
    assert status.json() == {
        "auth_required": True,
        "authenticated": False,
        "demo_mode": True,
    }

    # Dashboard pages and GET APIs stay browsable without login.
    for page in ("/", "/dashboard", "/crawls", "/reports", "/schedules", "/settings"):
        res = client.get(page, follow_redirects=False)
        assert res.status_code == 200, (page, res.status_code)
    assert client.get("/api/tasks").status_code == 200
    assert client.get("/api/reports").status_code == 200
    assert client.get("/api/settings").status_code == 200

    # All mutations remain locked behind authentication.
    for method, path, payload in (
        ("POST", "/api/crawl", {"url": "https://example.com"}),
        ("PUT", "/api/settings", {"max_pages": 10}),
        ("DELETE", "/api/reports/demo.example.com", None),
        ("POST", "/api/schedules", {"url": "https://example.com", "run_at_local": "2030-01-01T10:00"}),
    ):
        res = client.request(method, path, json=payload)
        assert res.status_code == 401, (method, path, res.status_code)
        assert "read-only demo mode" in res.json()["detail"].lower()

    # Signing in unlocks authenticated state and mutations.
    assert client.post("/api/auth/login", json={"token": "demo-secret"}).status_code == 200
    assert client.get("/api/auth/status").json()["authenticated"] is True
    assert (
        client.put(
            "/api/settings",
            json={"max_pages": 10},
            headers={"X-Requested-With": "XMLHttpRequest"},
        ).status_code
        == 200
    )


def test_seed_demo_data_is_idempotent(tmp_path):
    from backend.services.demo_seed import DEMO_DOMAIN, seed_demo_data
    from backend.services.task_manager import TaskManager

    output_dir = tmp_path / "output"
    tm = TaskManager(tmp_path / "tasks.json")
    assert seed_demo_data(tm, output_dir) is True
    assert (output_dir / DEMO_DOMAIN / "data.json").is_file()
    assert (output_dir / DEMO_DOMAIN / "report.md").is_file()
    assert (output_dir / DEMO_DOMAIN / "summary.json").is_file()
    assert len(tm.get_all_tasks()) == 1
    assert seed_demo_data(tm, output_dir) is False
    assert len(tm.get_all_tasks()) == 1
