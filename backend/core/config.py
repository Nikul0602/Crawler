"""Configuration for the crawling pipeline."""

from dataclasses import dataclass, field

from backend.paths import CHECKPOINT_FILE, OUTPUT_DIR
from backend.core.defaults import DEFAULTS


@dataclass
class PipelineConfig:
    """Master configuration for all pipeline stages."""

    # --- Global ---
    timeout: int = DEFAULTS.timeout   # seconds per stage
    min_content_length: int = 200    # minimum chars to consider content valid
    max_response_bytes: int = DEFAULTS.max_response_bytes
    # Runtime-only cooperative cancellation signal; never persisted or exposed.
    cancellation_event: object | None = None

    # --- Stage Toggles ---
    enable_crawl4ai: bool = True
    enable_scrapling: bool = True
    enable_jina: bool = False
    enable_curl_tls: bool = True
    enable_curl_rotated: bool = True
    enable_httpx: bool = True

    # --- Crawl4AI Config ---
    crawl4ai_headless: bool = True
    crawl4ai_wait_for: str = ""      # CSS selector to wait for (e.g., ".main-content")
    crawl4ai_js_code: str = ""       # JS to execute before extraction
    crawl4ai_wait_seconds: float = 3.0

    # --- Scrapling Config ---
    scrapling_headless: bool = True
    scrapling_wait_seconds: float = 3.0

    # --- Jina Config ---
    jina_api_key: str = ""           # Optional, for higher rate limits
    jina_base_url: str = "https://r.jina.ai/"

    # --- curl_cffi Config ---
    curl_impersonate: str = "chrome120"
    curl_rotated_max_retries: int = 4
    curl_rotated_base_delay: float = 2.0
    curl_rotated_max_jitter: float = 1.5
    curl_rotated_profiles: list[str] = field(default_factory=lambda: [
        "chrome120",
        "firefox120",
        "safari17_2_ios",
        "edge120",
    ])

    # --- Headers ---
    default_headers: dict = field(default_factory=lambda: {
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Accept-Encoding": "gzip, deflate, br",
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "none",
        "Sec-Fetch-User": "?1",
        "Upgrade-Insecure-Requests": "1",
    })

# ═══════════════════════════════════════════════════════════════════════
# Crawler config
# ═══════════════════════════════════════════════════════════════════════


@dataclass
class CrawlerConfig:
    """Configuration for the universal website crawler."""

    # Scope limits
    max_pages: int = DEFAULTS.max_pages                # hard cap on successfully crawled pages
    max_discovered_urls: int = DEFAULTS.max_discovered_urls     # hard cap on unique URLs to discover/enqueue
    max_depth: int = DEFAULTS.max_depth                  # max link-follow depth from homepage
    max_time_minutes: int = DEFAULTS.max_time          # time budget for entire crawl

    # Rate limiting
    request_delay: float = DEFAULTS.delay          # seconds between requests
    max_concurrent: int = DEFAULTS.concurrent             # concurrent fetches
    cancellation_grace_seconds: int = DEFAULTS.cancellation_grace_seconds

    # Crawl behaviour
    respect_robots: bool = True         # obey robots.txt

    # Checkpointing
    checkpoint_every: int = 25          # save state every N pages
    checkpoint_file: str = str(CHECKPOINT_FILE)

    # Output
    output_dir: str = str(OUTPUT_DIR)   # where to write reports
    output_formats: list[str] = field(default_factory=lambda: ["markdown", "json"])

    # Pipeline config (reused for per-page fetching)
    pipeline: PipelineConfig = field(default_factory=PipelineConfig)
