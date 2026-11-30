"""
Tests for the no-fetch guard implemented in:
  - backend/discovery/url_utils.py  (is_no_fetch_url)
  - backend/crawler/orchestrator.py (_run_crawl_loop no-fetch branch)

Plan reference: docs/plans/image_fetch_fix_plan.md
"""

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from backend.core.config import CrawlerConfig
from backend.crawler.orchestrator import CrawlOrchestrator
from backend.discovery.url_utils import is_no_fetch_url


# ── Tests 1 & 2: is_no_fetch_url() recognition ──────────────────────────────

class TestIsNoFetchUrl:
    """Plan item 1: recognises asset prefixes. Plan item 2: ordinary HTML -> False."""

    @pytest.mark.parametrize("url", [
        "https://arcbizz.com/_next/image?url=%2F_next%2Fstatic%2Fmedia%2FEdTech.d5bc4fae.png&w=256&q=75",
        "https://example.com/_next/static/chunks/main-abc123.js",
        "https://example.com/_next/static/css/app.css",
        "https://example.com/cdn-cgi/image/width=800,quality=75/photo.jpg",
        "https://example.com/cdn-cgi/mirage/123/image.png",
        "https://example.com/_ipx/w_800/hero.png",
        "https://example.com/_gatsby/image/abc123.png",
        "https://example.com/api/og?title=Hello+World",
        "https://example.com/api/opengraph",
        "https://example.com/api/thumbnail?id=42",
        "https://example.com/api/screenshot?url=https://other.com",
        "https://example.com/_NEXT/IMAGE?url=foo",
    ])
    def test_no_fetch_urls_return_true(self, url):
        assert is_no_fetch_url(url) is True, f"Expected True for: {url}"

    @pytest.mark.parametrize("url", [
        "https://arcbizz.com/",
        "https://arcbizz.com/about",
        "https://arcbizz.com/services/cloud-devops",
        "https://arcbizz.com/blog/ci-cd-pipeline-setup-guide",
        "https://arcbizz.com/hire-developers/frontend-developers",
        "https://example.com/api/jobs",
        "https://example.com/api/products?page=2",
        "",
        "https://example.com/services/image-processing",
        "https://example.com/next/steps",
    ])
    def test_html_urls_return_false(self, url):
        assert is_no_fetch_url(url) is False, f"Expected False for: {url}"

    def test_empty_string_returns_false(self):
        assert is_no_fetch_url("") is False


# ── Tests 3, 4, 5: orchestrator guard behaviour ──────────────────────────────

class TestOrchestratorNoFetchGuard:

    def _make_entry(self, url):
        entry = MagicMock()
        entry.url = url
        entry.depth = 1
        entry.priority = 2
        return entry

    @pytest.mark.asyncio
    async def test_no_fetch_url_not_sent_to_process_page(self):
        from backend.crawler.orchestrator import CrawlOrchestrator
        from backend.core.config import CrawlerConfig
        orch = CrawlOrchestrator(config=CrawlerConfig(max_pages=5, max_time_minutes=1))
        orch._base_url = "https://arcbizz.com"
        orch._base_domain = "arcbizz.com"

        asset_url = "https://arcbizz.com/_next/image?url=%2Ffoo.png&w=256&q=75"
        calls = [self._make_entry(asset_url), None]
        idx = 0

        async def fake_get():
            nonlocal idx
            val = calls[idx] if idx < len(calls) else None
            idx += 1
            return val

        orch._queue.get = fake_get
        orch._queue.mark_done = MagicMock()
        orch._queue.mark_abandoned = MagicMock()
        # orch._queue.stats = {"seen": 1}
        orch._robots = None

        process_page_mock = AsyncMock(return_value=None)
        orch._process_page = process_page_mock

        stop_reason = await orch._run_crawl_loop(
            start_time=asyncio.get_event_loop().time(),
            # progress_callback=None,
            cancellation_event=None,
        )

        process_page_mock.assert_not_called()
        orch._queue.mark_done.assert_called_once()
        assert len(orch._completed_pages) == 0
        assert stop_reason == "queue_empty"

    @pytest.mark.asyncio
    async def test_completed_page_count_not_incremented_for_asset(self):
        from backend.crawler.orchestrator import CrawlOrchestrator
        from backend.core.config import CrawlerConfig
        orch = CrawlOrchestrator(config=CrawlerConfig(max_pages=5, max_time_minutes=1))
        orch._base_url = "https://example.com"
        orch._base_domain = "example.com"

        calls = [self._make_entry("https://example.com/_next/static/chunks/main.js"), None]
        idx = 0

        async def fake_get():
            nonlocal idx
            val = calls[idx] if idx < len(calls) else None
            idx += 1
            return val

        orch._queue.get = fake_get
        orch._queue.mark_done = MagicMock()
        orch._queue.mark_abandoned = MagicMock()
        # orch._queue.stats = {"seen": 1}
        orch._robots = None
        orch._process_page = AsyncMock(return_value=None)

        before = len(orch._completed_pages)
        await orch._run_crawl_loop(
            start_time=asyncio.get_event_loop().time(),
            progress_callback=None,
            cancellation_event=None,
        )
        assert len(orch._completed_pages) == before

    @pytest.mark.asyncio
    async def test_mark_done_balances_queue_accounting(self):
        from backend.crawler.orchestrator import CrawlOrchestrator
        from backend.core.config import CrawlerConfig
        orch = CrawlOrchestrator(config=CrawlerConfig(max_pages=5, max_time_minutes=1))
        orch._base_url = "https://example.com"
        orch._base_domain = "example.com"

        asset_entries = [
            self._make_entry("https://example.com/_next/image?url=a.png&w=256&q=75"),
            self._make_entry("https://example.com/_next/image?url=b.png&w=384&q=75"),
            self._make_entry("https://example.com/cdn-cgi/image/w=800/c.jpg"),
        ]
        queue = list(asset_entries) + [None]
        idx = 0

        async def fake_get():
            nonlocal idx
            val = queue[idx] if idx < len(queue) else None
            idx += 1
            return val

        mark_done_mock = MagicMock()
        orch._queue.get = fake_get
        orch._queue.mark_done = mark_done_mock
        orch._queue.mark_abandoned = MagicMock()
        # orch._queue.stats = {"seen": 3}
        orch._robots = None
        orch._process_page = AsyncMock(return_value=None)

        await orch._run_crawl_loop(
            start_time=asyncio.get_event_loop().time(),
            progress_callback=None,
            cancellation_event=None,
        )

        assert mark_done_mock.call_count == len(asset_entries)
