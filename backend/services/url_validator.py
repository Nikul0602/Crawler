"""Compatibility wrapper for SSRF-safe crawl URL validation."""

from backend.core.net.safe_url import is_blocked_address as _blocked_address
from backend.core.net.safe_url import validate_public_url


def validate_crawl_url(url: str) -> str:
    return validate_public_url(url)
