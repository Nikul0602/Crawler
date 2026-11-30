"""Phase 1 security regression tests."""

from fastapi.testclient import TestClient

from backend.api.server import WriteRateLimiter
from backend.core.net import safe_url


def test_security_headers_are_present(api):
    server, *_ = api
    response = TestClient(server.app).get("/api/tasks")
    assert response.status_code == 200
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert "default-src 'self'" in response.headers["content-security-policy-report-only"]


def test_token_auth_accepts_bearer_and_cookie(api, monkeypatch):
    server, *_ = api
    monkeypatch.setenv("CRAWLMASTER_TOKEN", "test-token")
    client = TestClient(server.app)

    assert client.get("/api/tasks").status_code == 401
    assert client.get(
        "/api/tasks", headers={"Authorization": "Bearer test-token"}
    ).status_code == 200

    login = client.post("/api/auth/login", json={"token": "test-token"})
    assert login.status_code == 200
    assert client.get("/api/tasks").status_code == 200


def test_wrong_token_is_rejected(api, monkeypatch):
    server, *_ = api
    monkeypatch.setenv("CRAWLMASTER_TOKEN", "test-token")
    response = TestClient(server.app).post(
        "/api/auth/login", json={"token": "wrong-token"}
    )
    assert response.status_code == 401


def test_write_rate_limiter_caps_one_client():
    limiter = WriteRateLimiter(limit=2, window_seconds=60)
    assert limiter.allow("127.0.0.1")
    assert limiter.allow("127.0.0.1")
    assert not limiter.allow("127.0.0.1")
    assert limiter.allow("127.0.0.2")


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
