"""Single source of truth for crawler defaults and validation limits."""

from dataclasses import dataclass


@dataclass(frozen=True)
class CrawlDefaults:
    max_pages: int = 200
    max_discovered_urls: int = 1000
    max_depth: int = 5
    max_time: int = 30
    delay: float = 1.5
    concurrent: int = 3
    timeout: int = 30
    cancellation_grace_seconds: int = 30
    max_response_bytes: int = 5 * 1024 * 1024


DEFAULTS = CrawlDefaults()

LIMITS = {
    "max_pages": (1, 5000),
    "max_discovered_urls": (1, 100000),
    "max_depth": (1, 20),
    "max_time": (1, 1440),
    "delay": (0.0, 60.0),
    "concurrent": (1, 20),
    "timeout": (1, 600),
    "cancellation_grace_seconds": (1, 300),
}
