"""Stage 2: Scrapling - Reserve browser extraction with stealth."""

import asyncio
import time
import logging

from backend.core.models import CrawlResponse, CrawlAttempt, StageResult
from backend.core.config import PipelineConfig
from backend.core.net.safe_url import validate_public_url
from backend.core.cancellation_utils import (
    CancellationRequested,
    await_with_cancellation,
    raise_if_cancelled,
)

logger = logging.getLogger(__name__)

STAGE_NAME = "scrapling"


async def fetch(url: str, config: PipelineConfig) -> CrawlResponse:
    """
    Fetch URL using Scrapling's stealth browser.
    
    Uses StealthyFetcher which patches browser fingerprints,
    randomizes properties, and simulates human-like behavior.
    """
    if not config.enable_scrapling:
        return CrawlResponse(
            success=False,
            stage_name=STAGE_NAME,
            url=url,
            attempts=[CrawlAttempt(STAGE_NAME, StageResult.DISABLED)],
        )

    start = time.perf_counter()
    attempt = CrawlAttempt(stage_name=STAGE_NAME, result=StageResult.FAILED)
    cancellation_event = getattr(config, "cancellation_event", None)
    fetcher = None

    try:
        raise_if_cancelled(cancellation_event)
        url = validate_public_url(url)
        from scrapling import StealthyFetcher

        fetcher = StealthyFetcher(
            auto_match=True,    # Automatically match elements even if page changes
        )

        # StealthyFetcher.fetch is synchronous but runs browser internally
        # We run it in a thread to keep our async pipeline flowing
        response = await await_with_cancellation(
            asyncio.to_thread(
                fetcher.fetch,
                url,
                headless=config.scrapling_headless,
                network_idle=True,
                timeout=config.timeout * 1000,
            ),
            cancellation_event,
        )
        raise_if_cancelled(cancellation_event)

        if response and response.status == 200:
            # Get the full page text content
            page_text = response.get_all_text() if hasattr(response, 'get_all_text') else ""
            page_html = response.html_content if hasattr(response, 'html_content') else str(response)

            # Fallback: convert adaptor to text
            if not page_text and hasattr(response, 'text'):
                page_text = response.text

            content = page_text or page_html or ""

            if len(content.encode("utf-8")) > config.max_response_bytes:
                raise ValueError("Response exceeded the configured 5 MB limit")

            if len(content) >= config.min_content_length:
                elapsed = time.perf_counter() - start
                attempt.result = StageResult.SUCCESS
                attempt.content_length = len(content)
                attempt.status_code = response.status
                attempt.duration_seconds = elapsed

                logger.info(
                    f"[{STAGE_NAME}] ✅ Success: {len(content)} chars in {elapsed:.1f}s"
                )

                return CrawlResponse(
                    success=True,
                    html=page_html,
                    text=page_text,
                    status_code=response.status,
                    stage_name=STAGE_NAME,
                    attempts=[attempt],
                    url=url,
                )

        attempt.error_message = f"Status: {getattr(response, 'status', 'unknown')}"
        attempt.status_code = getattr(response, 'status', 0)
        logger.warning(f"[{STAGE_NAME}] ⚠️ {attempt.error_message}")

    except ImportError:
        attempt.error_message = "scrapling not installed"
        logger.error(f"[{STAGE_NAME}] ❌ scrapling not installed")
    except CancellationRequested:
        # Scrapling exposes different cleanup methods across versions. Use a
        # best-effort close/stop/shutdown hook when available; the configured
        # fetch timeout remains the safety boundary for a synchronous worker.
        if fetcher is not None:
            for method_name in ("close", "stop", "shutdown"):
                closer = getattr(fetcher, method_name, None)
                if callable(closer):
                    try:
                        await asyncio.to_thread(closer)
                    except Exception:
                        logger.debug("[%s] fetcher cleanup failed", STAGE_NAME, exc_info=True)
                    break
        raise
    except Exception as e:
        attempt.error_message = str(e)
        logger.error(f"[{STAGE_NAME}] ❌ Error: {e}")

    attempt.duration_seconds = time.perf_counter() - start
    return CrawlResponse(
        success=False,
        stage_name=STAGE_NAME,
        url=url,
        attempts=[attempt],
    )
