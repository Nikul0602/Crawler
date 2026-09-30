# Plan: Prevent Binary Asset URLs from Entering the Page-Crawl Pipeline

## Confirmed problem

`tests/logs.txt` contains 60 `/_next/image` failures. Each reaches Crawl4AI
and ends with `Page.goto: Download is starting`. These Next.js image-optimizer
URLs return image bytes rather than HTML and must not enter the page pipeline.

## Current implementation status

`backend/discovery/url_utils.py` already defines `_NO_FETCH_PATH_SEGMENTS`,
including `/_next/image`, and `is_no_fetch_url(url)`. The fix is not complete:
`backend/crawler/orchestrator.py` neither imports nor calls that helper. The
queue loop currently passes every dequeued URL to `_process_page()`. Therefore,
restarting the server alone will not solve the issue; the source code must first
be changed.

The logs prove that binary URLs were attempted, but do not prove whether that
was caused by stale process memory, a failed patch, or another process. Those
causes should not be stated as facts without separate verification.

## Solution

Import the helper in `backend/crawler/orchestrator.py`:

```python
from backend.discovery.url_utils import (
    normalize_url,
    extract_base_domain,
    classify_url_priority,
    is_no_fetch_url,
)
```

In `_run_crawl_loop()`, immediately after obtaining an entry and checking for
`None`, add:

```python
if is_no_fetch_url(entry.url):
    logger.debug(f"[no-fetch] Skipping binary asset URL: {entry.url}")
    self._queue.mark_done()
    continue
```

This keeps the URL in the queue's seen set, balances queue accounting, avoids a
page-crawl task and `max_pages` slot, and prevents Crawl4AI from receiving the
binary asset. The asset should not become a `PageData` record; it may still be
represented by discovered-URL counters.

## URL-matching hardening

`is_no_fetch_url()` currently uses substring matching. Prefer path-prefix
matching to avoid accidental matches:

```python
for segment in _NO_FETCH_PATH_SEGMENTS:
    if path == segment.rstrip("/") or path.startswith(segment):
        return True
```

This must continue recognizing `/_next/image?url=...` and
`/_next/static/chunks/...` while rejecting unrelated paths.

## Tests

Add tests for:

1. `is_no_fetch_url()` recognizing `/_next/image` and supported asset prefixes.
2. Ordinary HTML URLs returning `False`.
3. A no-fetch queue entry being marked done without invoking `_process_page()`.
4. Skipped assets not increasing the completed-page count.
5. Balanced queue `task_done()` accounting.

## Deployment and verification

1. Implement the source change.
2. Run the test suite.
3. Stop and restart the server with `python main.py --mode server`.
4. Crawl the affected site again.
5. Confirm there are no Crawl4AI `ACS-GOTO` or `Download is starting` errors
   for `/_next/image`.
6. Confirm ordinary pages still produce `[FETCH]`, `[SCRAPE]`, and
   `[COMPLETE]` logs.

## Completion criteria

The fix is complete only when the orchestrator invokes `is_no_fetch_url()`, the
skip path is tested, the server has been restarted, and a verification crawl
shows binary assets are discovered but never sent to the page-fetch pipeline.
