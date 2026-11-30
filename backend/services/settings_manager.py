"""Settings manager — persists user preferences to data/settings.json.

Implements secret masking for jina_api_key: the stored value is never
returned raw by get_settings(); only a masked placeholder is sent to
the frontend.  If the masked placeholder is received back on update,
the existing stored secret is retained unchanged.
"""

import os
from pathlib import Path
from typing import Any, Dict

from backend.paths import SETTINGS_FILE
from backend.core.defaults import DEFAULTS, LIMITS
from backend.services.storage import write_json_atomic, read_json_safe
from backend.services.secret_store import read_secret, write_secret

_JINA_KEY_MASK = "sk-••••••••"

DEFAULT_SETTINGS: Dict[str, Any] = {
    # Crawler defaults
    "max_pages": DEFAULTS.max_pages,
    "max_depth": DEFAULTS.max_depth,
    "concurrent": DEFAULTS.concurrent,
    "delay": DEFAULTS.delay,
    "max_time": DEFAULTS.max_time,
    "max_discovered_urls": DEFAULTS.max_discovered_urls,
    "timeout": DEFAULTS.timeout,
    "cancellation_grace_seconds": DEFAULTS.cancellation_grace_seconds,
    "respect_robots": True,
    # Pipeline stage toggles
    "enable_crawl4ai": True,
    "enable_scrapling": True,
    "enable_jina": False,
    "enable_curl_tls": True,
    "enable_curl_rotated": True,
    "enable_httpx": True,
    # External keys (stored but never returned raw)
    "jina_api_key": "",
    # UI preferences
    "theme": "light",
    "polling_interval": 2,
    "task_retention_days": 30,
    "task_retention_max": 500,
}


class SettingsManager:
    def __init__(self, storage_file: Path = SETTINGS_FILE):
        self.storage_file = Path(storage_file)
        self.secret_file = self.storage_file.with_name("jina_api_key.enc")

    # ── Internal helpers ────────────────────────────────────────────────────

    def _load_raw(self) -> Dict[str, Any]:
        """Load settings and migrate any legacy plaintext Jina key."""
        saved = read_json_safe(self.storage_file, {})
        legacy_key = saved.pop("jina_api_key", "")
        if legacy_key and not read_secret(self.secret_file):
            write_secret(self.secret_file, str(legacy_key))
        if legacy_key:
            self._save(saved)
        merged = {**DEFAULT_SETTINGS, **saved}
        env_key = os.getenv("JINA_API_KEY", "").strip()
        if env_key:
            merged["jina_api_key"] = env_key
        else:
            merged["jina_api_key"] = read_secret(self.secret_file)
        return merged

    def _save(self, data: Dict[str, Any]):
        write_json_atomic(self.storage_file, data)

    # ── Public API ──────────────────────────────────────────────────────────

    def get_settings(self) -> Dict[str, Any]:
        """Return current settings with jina_api_key redacted."""
        raw = self._load_raw()
        result = {k: v for k, v in raw.items() if k != "jina_api_key"}
        # Replace with safe summary
        has_key = bool(raw.get("jina_api_key", ""))
        result["has_jina_key"] = has_key
        result["jina_key_masked"] = _JINA_KEY_MASK if has_key else ""
        result["jina_key_managed_by_env"] = bool(os.getenv("JINA_API_KEY", "").strip())
        return result

    def update_settings(self, updates: Dict[str, Any]) -> Dict[str, Any]:
        """Validate and persist settings updates.

        If the masked placeholder is submitted for jina_api_key, the existing
        stored secret is retained.  Returns masked settings.
        """
        raw = self._load_raw()

        allowed_keys = set(DEFAULT_SETTINGS.keys())
        for key, value in updates.items():
            if key not in allowed_keys:
                continue
            # Secret retention: don't overwrite with the mask
            if key == "jina_api_key":
                if os.getenv("JINA_API_KEY", "").strip():
                    continue  # environment is authoritative
                if value == _JINA_KEY_MASK or value == "":
                    continue  # keep existing encrypted value
                if not write_secret(self.secret_file, str(value)):
                    raise ValueError(
                        "Set CRAWLMASTER_SECRET_KEY before storing a Jina API key"
                    )
                continue
            if key in {"max_pages", "max_depth", "concurrent", "max_time", "max_discovered_urls", "timeout", "cancellation_grace_seconds", "task_retention_days", "task_retention_max"}:
                value = int(value)
                limits = {**LIMITS, "task_retention_days": (1, 3650), "task_retention_max": (1, 100000)}
                low, high = limits[key]
                if not low <= value <= high:
                    raise ValueError(f"{key} must be between {low} and {high}")
            elif key == "delay":
                value = float(value)
                if not 0.0 <= value <= 60.0:
                    raise ValueError("delay must be between 0 and 60")
            elif key == "theme" and value not in {"light", "dark", "system"}:
                raise ValueError("theme must be light, dark, or system")
            elif key == "polling_interval" and value not in {0, 2, 5, 10}:
                raise ValueError("polling_interval must be 0, 2, 5, or 10")
            # Basic type coercion / validation
            expected_type = type(DEFAULT_SETTINGS[key])
            try:
                if expected_type == bool:
                    raw[key] = bool(value)
                elif expected_type == int:
                    raw[key] = int(value)
                elif expected_type == float:
                    raw[key] = float(value)
                else:
                    raw[key] = value
            except (ValueError, TypeError):
                pass  # skip invalid values

        self._save(raw)
        return self.get_settings()

    def reset_settings(self) -> Dict[str, Any]:
        """Reset all settings to factory defaults."""
        self._save(dict(DEFAULT_SETTINGS))
        try:
            self.secret_file.unlink()
        except FileNotFoundError:
            pass
        return self.get_settings()

    def get_effective_pipeline_config(self) -> Dict[str, Any]:
        """Return pipeline-relevant settings with the real jina_api_key.

        Used by the crawl runner to build PipelineConfig — never sent to frontend.
        """
        raw = self._load_raw()
        return {
            "timeout": raw.get("timeout", DEFAULTS.timeout),
            "cancellation_grace_seconds": raw.get(
                "cancellation_grace_seconds", DEFAULTS.cancellation_grace_seconds
            ),
            "enable_crawl4ai": raw.get("enable_crawl4ai", True),
            "enable_scrapling": raw.get("enable_scrapling", True),
            "enable_jina": raw.get("enable_jina", False),
            "enable_curl_tls": raw.get("enable_curl_tls", True),
            "enable_curl_rotated": raw.get("enable_curl_rotated", True),
            "enable_httpx": raw.get("enable_httpx", True),
            "jina_api_key": raw.get("jina_api_key", ""),
        }

    def get_effective_crawler_config(self) -> Dict[str, Any]:
        """Return crawler-relevant settings for use as crawl defaults."""
        raw = self._load_raw()
        return {
            "max_pages": raw.get("max_pages", DEFAULTS.max_pages),
            "max_depth": raw.get("max_depth", DEFAULTS.max_depth),
            "concurrent": raw.get("concurrent", DEFAULTS.concurrent),
            "delay": raw.get("delay", DEFAULTS.delay),
            "max_time": raw.get("max_time", DEFAULTS.max_time),
            "max_discovered_urls": raw.get("max_discovered_urls", DEFAULTS.max_discovered_urls),
            "timeout": raw.get("timeout", DEFAULTS.timeout),
            "cancellation_grace_seconds": raw.get(
                "cancellation_grace_seconds", DEFAULTS.cancellation_grace_seconds
            ),
            "no_robots": not raw.get("respect_robots", True),
        }


settings_manager = SettingsManager()
