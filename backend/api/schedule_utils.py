"""Shared schedule validation and crawl-request construction helpers."""

import re
from datetime import datetime, timezone, timedelta

from fastapi import HTTPException

from backend.api.schemas import CrawlRequest
from backend.core.defaults import DEFAULTS, LIMITS
from backend.services.url_validator import validate_crawl_url

try:
    from zoneinfo import ZoneInfo
    IST = ZoneInfo("Asia/Kolkata")
except Exception:
    IST = timezone(timedelta(hours=5, minutes=30), "IST")

RUN_AT_LOCAL_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$")


def validate_run_at_local(local_str: str, tz: str = "Asia/Kolkata") -> str:
    """Convert a naive IST wall-clock value to a future UTC ISO timestamp."""
    if tz != "Asia/Kolkata":
        raise HTTPException(status_code=400, detail="Only Asia/Kolkata timezone is allowed")
    if not isinstance(local_str, str) or not RUN_AT_LOCAL_RE.match(local_str):
        raise HTTPException(
            status_code=400,
            detail="run_at_local must be naive YYYY-MM-DDTHH:MM without timezone suffix",
        )
    try:
        naive = datetime.fromisoformat(local_str)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date/time; expected YYYY-MM-DDTHH:MM")
    if naive.tzinfo is not None:
        raise HTTPException(status_code=400, detail="run_at_local must not contain timezone info")
    utc = naive.replace(tzinfo=IST).astimezone(timezone.utc)
    if utc <= datetime.now(timezone.utc):
        raise HTTPException(status_code=400, detail="Run time must be in the future (IST)")
    return utc.isoformat()


def build_crawl_request(schedule: dict, url_validator=validate_crawl_url) -> CrawlRequest:
    """Build a validated crawl request from a persisted schedule."""
    url = url_validator(schedule.get("url", ""))
    cfg = schedule.get("config") or {}

    def _clamp(value, default, lo, hi, cast):
        try:
            return max(lo, min(cast(value if value is not None else default), hi))
        except (TypeError, ValueError):
            return default

    return CrawlRequest(
        url=url,
        max_pages=_clamp(cfg.get("max_pages"), DEFAULTS.max_pages, *LIMITS["max_pages"], int),
        max_depth=_clamp(cfg.get("max_depth"), DEFAULTS.max_depth, *LIMITS["max_depth"], int),
        max_time=_clamp(cfg.get("max_time"), DEFAULTS.max_time, *LIMITS["max_time"], int),
        delay=_clamp(cfg.get("delay"), DEFAULTS.delay, *LIMITS["delay"], float),
        concurrent=_clamp(cfg.get("concurrent"), DEFAULTS.concurrent, *LIMITS["concurrent"], int),
        max_discovered_urls=_clamp(cfg.get("max_discovered_urls"), DEFAULTS.max_discovered_urls, *LIMITS["max_discovered_urls"], int),
        timeout=_clamp(cfg.get("timeout"), DEFAULTS.timeout, *LIMITS["timeout"], int),
        cancellation_grace_seconds=_clamp(cfg.get("cancellation_grace_seconds"), DEFAULTS.cancellation_grace_seconds, *LIMITS["cancellation_grace_seconds"], int),
        no_robots=bool(cfg.get("no_robots", False)),
    )


def task_config_from_request(req: CrawlRequest) -> dict:
    return {
        "max_pages": req.max_pages,
        "max_depth": req.max_depth,
        "max_time": req.max_time,
        "delay": req.delay,
        "concurrent": req.concurrent,
        "max_discovered_urls": req.max_discovered_urls,
        "timeout": req.timeout,
        "cancellation_grace_seconds": req.cancellation_grace_seconds,
        "no_robots": req.no_robots,
    }
