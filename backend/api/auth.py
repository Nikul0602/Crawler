"""Authentication helpers for the CrawlMaster HTTP API."""

import hmac
import os

from fastapi import Request

SESSION_COOKIE = "crawlmaster_session"


def configured_token() -> str:
    return os.getenv("CRAWLMASTER_TOKEN", "").strip()


def token_from_request(request: Request) -> str:
    authorization = request.headers.get("authorization", "")
    scheme, _, value = authorization.partition(" ")
    if scheme.lower() == "bearer":
        return value.strip()
    return request.cookies.get(SESSION_COOKIE, "")


def is_authenticated(request: Request) -> bool:
    expected = configured_token()
    return bool(expected and hmac.compare_digest(token_from_request(request), expected))


def same_origin_request(request: Request) -> bool:
    origin = request.headers.get("origin")
    if not origin:
        return False
    return origin == f"{request.url.scheme}://{request.headers.get('host', '')}"
