"""Pydantic request and response schemas for the CrawlMaster API."""

import re
from typing import Literal, Optional

from pydantic import BaseModel, Field, field_validator

from backend.core.defaults import LIMITS

RUN_AT_LOCAL_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$")


class CrawlRequest(BaseModel):
    url: str
    max_pages: Optional[int] = Field(default=None, ge=LIMITS["max_pages"][0], le=LIMITS["max_pages"][1])
    max_depth: Optional[int] = Field(default=None, ge=LIMITS["max_depth"][0], le=LIMITS["max_depth"][1])
    max_time: Optional[int] = Field(default=None, ge=LIMITS["max_time"][0], le=LIMITS["max_time"][1])
    delay: Optional[float] = Field(default=None, ge=LIMITS["delay"][0], le=LIMITS["delay"][1])
    concurrent: Optional[int] = Field(default=None, ge=LIMITS["concurrent"][0], le=LIMITS["concurrent"][1])
    max_discovered_urls: Optional[int] = Field(default=None, ge=LIMITS["max_discovered_urls"][0], le=LIMITS["max_discovered_urls"][1])
    timeout: Optional[int] = Field(default=None, ge=LIMITS["timeout"][0], le=LIMITS["timeout"][1])
    cancellation_grace_seconds: Optional[int] = Field(default=None, ge=LIMITS["cancellation_grace_seconds"][0], le=LIMITS["cancellation_grace_seconds"][1])
    no_robots: Optional[bool] = None


def _check_run_at_local_format(v: str) -> str:
    if "Z" in v or "z" in v or "+" in v[10:] or "-" in v[10:]:
        raise ValueError("run_at_local must not include a timezone suffix")
    if not RUN_AT_LOCAL_RE.match(v):
        raise ValueError("run_at_local must be YYYY-MM-DDTHH:MM")
    return v


class ScheduleCreateRequest(BaseModel):
    """One-time schedule. ``run_at_local`` is a naive IST wall-clock value."""
    name: str = ""
    url: str
    run_at_local: str
    timezone: Literal["Asia/Kolkata"] = "Asia/Kolkata"
    request_config: dict = Field(default_factory=dict)

    @field_validator("run_at_local")
    @classmethod
    def check_format(cls, v: str) -> str:
        return _check_run_at_local_format(v)


class ScheduleUpdateRequest(BaseModel):
    """Partial schedule update; only supplied fields change."""
    name: Optional[str] = None
    url: Optional[str] = None
    run_at_local: Optional[str] = None
    timezone: Literal["Asia/Kolkata"] = "Asia/Kolkata"
    request_config: Optional[dict] = None

    @field_validator("run_at_local")
    @classmethod
    def check_format(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        return _check_run_at_local_format(v)


class SettingsUpdateRequest(BaseModel):
    max_pages: Optional[int] = Field(default=None, ge=1, le=5000)
    max_depth: Optional[int] = Field(default=None, ge=1, le=20)
    concurrent: Optional[int] = Field(default=None, ge=1, le=20)
    delay: Optional[float] = Field(default=None, ge=0.0, le=60.0)
    max_time: Optional[int] = Field(default=None, ge=1, le=1440)
    max_discovered_urls: Optional[int] = Field(default=None, ge=LIMITS["max_discovered_urls"][0], le=LIMITS["max_discovered_urls"][1])
    timeout: Optional[int] = Field(default=None, ge=LIMITS["timeout"][0], le=LIMITS["timeout"][1])
    cancellation_grace_seconds: Optional[int] = Field(default=None, ge=LIMITS["cancellation_grace_seconds"][0], le=LIMITS["cancellation_grace_seconds"][1])
    respect_robots: Optional[bool] = None
    enable_crawl4ai: Optional[bool] = None
    enable_scrapling: Optional[bool] = None
    enable_jina: Optional[bool] = None
    enable_curl_tls: Optional[bool] = None
    enable_curl_rotated: Optional[bool] = None
    enable_httpx: Optional[bool] = None
    jina_api_key: Optional[str] = None
    theme: Optional[Literal["light", "dark", "system"]] = None
    polling_interval: Optional[Literal[0, 2, 5, 10]] = None
    task_retention_days: Optional[int] = Field(default=None, ge=1, le=3650)
    task_retention_max: Optional[int] = Field(default=None, ge=1, le=100000)


class LoginRequest(BaseModel):
    token: str
