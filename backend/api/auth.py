"""Authentication helpers for the CrawlMaster HTTP API."""

import hashlib
import hmac
import os
import secrets
import threading
import time

from fastapi import Request

SESSION_COOKIE = "crawlmaster_session"
_SESSION_LOCK = threading.Lock()
# Maps SHA-256 hex digest of opaque cookie value -> (expires_monotonic, token_digest)
_SESSIONS: dict[str, tuple[float, bytes]] = {}
_MAX_SESSIONS = 1024


def session_ttl_seconds() -> int:
    raw = os.getenv("CRAWLMASTER_SESSION_TTL_SECONDS", "86400")
    try:
        return max(60, int(raw))
    except ValueError:
        return 86400


def _token_digest(token: str) -> bytes:
    return hashlib.sha256(token.encode("utf-8")).digest()


def _prune_expired(now: float) -> None:
    expired = [key for key, (expires_at, _) in _SESSIONS.items() if expires_at <= now]
    for key in expired:
        _SESSIONS.pop(key, None)


def create_session(token: str) -> str:
    """Mint an opaque session cookie bound to the active access token."""
    raw_session = secrets.token_urlsafe(32)
    session_key = hashlib.sha256(raw_session.encode("utf-8")).hexdigest()
    now = time.monotonic()
    with _SESSION_LOCK:
        _prune_expired(now)
        if len(_SESSIONS) >= _MAX_SESSIONS:
            oldest = min(_SESSIONS.items(), key=lambda item: item[1][0])[0]
            _SESSIONS.pop(oldest, None)
        _SESSIONS[session_key] = (now + session_ttl_seconds(), _token_digest(token))
    return raw_session


def is_valid_session(session_id: str, expected_token: str) -> bool:
    if not session_id or not expected_token:
        return False
    session_key = hashlib.sha256(session_id.encode("utf-8")).hexdigest()
    now = time.monotonic()
    expected_digest = _token_digest(expected_token)
    with _SESSION_LOCK:
        entry = _SESSIONS.get(session_key)
        if entry is None:
            return False
        expires_at, bound_digest = entry
        if expires_at <= now:
            _SESSIONS.pop(session_key, None)
            return False
    return hmac.compare_digest(bound_digest, expected_digest)


def cookie_should_be_secure(request: Request) -> bool:
    override = os.getenv("CRAWLMASTER_COOKIE_SECURE", "").strip().lower()
    if override in {"1", "true", "yes"}:
        return True
    if override in {"0", "false", "no"}:
        return False
    forwarded = request.headers.get("x-forwarded-proto", "").split(",", 1)[0].strip().lower()
    return request.url.scheme.lower() == "https" or forwarded == "https"


def configured_token() -> str:
    return os.getenv("CRAWLMASTER_TOKEN", "").strip()


def demo_mode_enabled() -> bool:
    return os.getenv("CRAWLMASTER_DEMO_MODE", "").strip().lower() in {"1", "true", "yes"}


def bearer_token_from_request(request: Request) -> str:
    authorization = request.headers.get("authorization", "")
    scheme, _, value = authorization.partition(" ")
    if scheme.lower() == "bearer":
        return value.strip()
    return ""


def token_from_request(request: Request) -> str:
    return bearer_token_from_request(request) or request.cookies.get(SESSION_COOKIE, "")


def is_authenticated(request: Request) -> bool:
    expected = configured_token()
    if not expected:
        return False
    bearer = bearer_token_from_request(request)
    if bearer:
        return hmac.compare_digest(bearer, expected)
    session_id = request.cookies.get(SESSION_COOKIE, "")
    return is_valid_session(session_id, expected)


def same_origin_request(request: Request) -> bool:
    origin = request.headers.get("origin")
    if not origin:
        return False
    return origin == f"{request.url.scheme}://{request.headers.get('host', '')}"
