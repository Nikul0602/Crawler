# CrawlMaster — Project Analysis & Improvement Report

**Date:** 2026-10-05 **Scope:** `backend/`, `frontend/`, `main.py`, `pytest.ini`, `README.md`, `requirements.txt`

**Verification note:** This report was rechecked against the current implementation on 2026-10-05. The follow-up implementation has already resolved the task-list limit, manual `schedule_exists` contract, schedule-claim stale-request race, and default server reload concerns.

---

## 1. Executive Summary

CrawlMaster is a solid single-user crawler with a well-thought-out core: a 6-stage fetch fallback,
a bounded async crawl loop, v2 checkpoints, atomic JSON storage, cooperative cancellation, and a
carefully locked schedule-claim flow. The main gaps are **security (no auth, partial SSRF protection,
`0.0.0.0` bind)**, **scalability (JSON-file persistence, a thread + event loop per crawl, rewriting the
whole task file on every page)**, **a monolithic API module**, **dependency hygiene**, and an
**unfinished frontend** (placeholder buttons, a hardcoded polling interval, silent errors).

| Area | Health | Top issue |
|---|---|---|
| Security | 🔴 Weak | No auth + `0.0.0.0` bind + SSRF only checked at the entry URL |
| Backend architecture | 🟡 Fair | `server.py` is 1,037 lines; config is duplicated |
| Crawl engine | 🟢 Good | Stage fallback has no per-domain memory (slow) |
| Persistence | 🟡 Fair | `tasks.json` is rewritten on every progress tick and never pruned |
| Frontend | 🟡 Fair | Placeholder UI, duplicated layout, no error feedback |
| CLI (`main.py`) | 🟡 Fair | Dead code in `--all-jobs`, calls private methods |
| Dependencies | 🔴 Weak | Unused/wrong packages, no lock file, test deps mixed in with runtime deps |
| Testing | 🟡 Fair | No coverage for the crawl engine, stages, extractors, or exporters |
| Docs / Repo hygiene | 🟡 Fair | README contradicts code; stray files in the repo root |

---

## 2. Improvements by Section

### 2.1 Security (Highest Priority)

| # | Finding | Location | Recommendation |
|---|---|---|---|
| S1 | The CLI server launcher binds to `0.0.0.0`; running `backend.api.server` directly defaults to `127.0.0.1` | [main.py:416](file:///d:/YT/Crawler/main.py#L416) | Make the CLI default to `127.0.0.1`; require explicit opt-in for network exposure and add `--host/--port` flags |
| S2 | No authentication/authorization on any endpoint (including delete, settings, and clear-checkpoint) | [server.py](file:///d:/YT/Crawler/backend/api/server.py) | Add an API-token or session login (FastAPI dependency) |
| S3 | SSRF validation only runs on the **start URL**. Redirects (`follow_redirects=True`), sitemap URLs, discovered links, and browser stages are not re-validated | [stage_httpx.py:53](file:///d:/YT/Crawler/backend/stages/stage_httpx.py#L53), [orchestrator.py](file:///d:/YT/Crawler/backend/crawler/orchestrator.py) | Validate every URL before fetching; use a custom transport that checks the resolved IP at connect time (protects against DNS rebinding); validate every redirect hop |
| S4 | `rerun` does **not** re-validate the stored URL | [server.py:662](file:///d:/YT/Crawler/backend/api/server.py#L662-L686) | Call `validate_crawl_url()` again on rerun |
| S5 | `validate_crawl_url` blocks a fixed list of hosts but misses IPv4-mapped IPv6, `is_global` checks, and CGNAT (`100.64/10`) | [url_validator.py](file:///d:/YT/Crawler/backend/services/url_validator.py) | Use `not address.is_global` and unwrap `ipv4_mapped` |
| S6 | Jina API key is stored in plaintext in `data/settings.json` | [settings_manager.py](file:///d:/YT/Crawler/backend/services/settings_manager.py) | Load it from an env var / `.env` (python-dotenv) or the OS keyring |
| S7 | No CSRF protection, CORS policy, or security headers (CSP, X-Frame-Options) | server | Add middleware; once a CSP is in place, remove inline styles from templates |
| S8 | Uncapped concurrent crawls → easy resource exhaustion (DoS) | [server.py:578](file:///d:/YT/Crawler/backend/api/server.py#L578) | Add a global semaphore / max active crawls, plus per-IP rate limiting |
| S9 | Frontend loads its notification icon from a third-party CDN (flaticon) | [app.js:260](file:///d:/YT/Crawler/frontend/scripts/app.js#L260) | Use the local `/static/assets/logo.png` |
| S10 | The Jina stage sends target URLs to a third-party service, which can leak internal/private targets | `stage_jina.py` | Document this; keep Jina disabled by default for sensitive use |

### 2.2 Backend Architecture

| # | Finding | Recommendation |
|---|---|---|
| A1 | `server.py` (1,037 lines) mixes models, scheduler, worker, report publishing, and every route | Split it into `api/routes/{crawl,tasks,reports,schedules,settings,system}.py` (`APIRouter`), plus `api/schemas.py`, `services/scheduler.py`, and `services/crawl_runner.py` |
| A2 | Each crawl runs `asyncio.run()` in its own thread via `to_thread` (one thread + one event loop per crawl) | Run crawls directly on the main loop. If isolation is needed, use a bounded worker pool/queue (e.g. `arq`, `dramatiq`, or a simple `asyncio.Queue` + N workers) |
| A3 | Config is built three times (`CrawlerConfig` → orchestrator kwargs) in both `main.py` and `server.py` | Make `CrawlOrchestrator.__init__(config: CrawlerConfig)` take a single config object |
| A4 | Hardcoded values: `max_discovered_urls=1000`, `timeout=30`, `cancellation_grace_seconds` | Expose them in settings and the API |
| A5 | Default values (200/5/30/1.5/3) are repeated in `main.py`, `server.py`, `settings_manager.py`, and `rerun_task` | Single source of truth: `backend/core/defaults.py` |
| A6 | Two modules named `cancellation.py` (`core/` and `services/`) | Rename them, e.g. `core/cancellation_utils.py` and `services/worker_registry.py` |
| A7 | Module-level singletons (`task_manager`, `schedule_manager`, …) are created at import time and do disk I/O | Use FastAPI dependency injection / app state, created in `lifespan`. This also makes testing easier |
| A8 | Windows `set_event_loop_policy` is deprecated (Python 3.14+) | Use `asyncio.Runner(loop_factory=...)` or uvicorn's `--loop` option |
| A9 | Empty file `extraction/link_discoverer.py` | Delete it |
| A10 | The broad `except Exception` in `_async_crawl_task` stores only `str(e)` | Log the traceback (`logger.exception`) and keep a structured error code |

### 2.3 Crawl Engine (Pipeline, Orchestrator, Discovery, Extraction)

| # | Finding | Recommendation |
|---|---|---|
| C1 | The pipeline retries all 6 stages from Stage 1 for **every page**. If Crawl4AI is blocked on a domain, every page pays up to 6× the timeout | Add **per-domain stage memory**: remember the stage that last succeeded and start there |
| C2 | No HTTP-status awareness: a 404 or 410 still falls through all 6 stages | Short-circuit on definitive statuses (404/410/401) |
| C3 | No retry/backoff on 429/503, and `Retry-After` is ignored | Add an exponential backoff policy per domain |
| C4 | Rate limiting is per orchestrator only, not global per domain (two tasks on the same domain double the load) | Add a shared per-domain rate limiter |
| C5 | `_failed_urls` gets no structured reason (always "All stages failed") | Store the per-stage errors from `response.attempts` |
| C6 | No conditional requests (ETag/Last-Modified) and no content-hash dedup | Skip unchanged pages on reruns; dedupe pages with identical content (e.g. a canonical URL behind different query strings) |
| C7 | `_completed_pages` holds every `PageData` in memory (raw_text, html-derived data) | Stream pages to disk (JSONL) while crawling; build aggregates incrementally |
| C8 | Platform detection uses simple substring signals | Extend it (e.g. Wappalyzer-style fingerprints) or make it pluggable |
| C9 | Robots: if fetching robots.txt fails there is no explicit policy, and only one user-agent is used | Define fail-open/closed behavior and a configurable UA |
| C10 | No crawl-scope options (include/exclude patterns, subdomain toggle, query-string handling) | Add `include_patterns`, `exclude_patterns`, and `allow_subdomains` to `CrawlRequest` |
| C11 | The legacy job extractor is reached through private methods in `main.py` | Add a public `extract(response, it_only: bool)` API |

### 2.4 Persistence & Data

| # | Finding | Recommendation |
|---|---|---|
| D1 | `progress_callback` → `update_task` → rewrites the **entire** `tasks.json` with fsync on every page | Throttle progress writes (e.g. every 2 s), keep live progress in memory only |
| D2 | `tasks.json` grows without limit | Add retention (keep the last N tasks or N days) plus a cleanup endpoint |
| D3 | JSON-file storage only works for a single process; the README acknowledges this | Move to **SQLite** (via `sqlmodel`/`aiosqlite`) for tasks, schedules, and settings, with an easy path to Postgres later |
| D4 | Reports are stored by domain, so each new crawl overwrites the previous one and there is no history | Use `output/<domain>/<timestamp or task_id>/` plus a `latest` pointer, which enables diffing between crawls |
| D5 | `read_json_safe` silently returns `{}` on corruption, so the next save wipes the data | Log the error, back up the corrupt file, and refuse to overwrite it |
| D6 | `crawl_state.json` (2.2 MB) sits in the repo root (CLI legacy path) | Move the CLI checkpoint to `data/checkpoints/cli_<domain>.json` |
| D7 | `get_active_domains()` only counts `Running`, not `Queued` | Include all `ACTIVE_STATUSES` |

### 2.5 API Design

| # | Finding | Recommendation |
|---|---|---|
| P1 | Two identical endpoints: `/api/tasks/{id}` and `/api/status/{id}` | Deprecate one |
| P2 | Frontend polls every 2 s and still requests **all** tasks each time; the backend now supports an optional validated `limit` parameter, but the frontend does not use it | Use the backend limit for recent-task views, add filters (`status`, `since`), and consider **SSE/WebSocket** for live progress |
| P3 | No versioning (`/api/v1`), and responses are untyped dicts | Add `response_model`s so the OpenAPI docs are accurate |
| P4 | `/api/system/checkpoints/{task_id}` does not validate the path parameter | Validate it as a UUID (prevents `..`-style input) |
| P5 | No health/metrics endpoints | Add `/healthz` and a `/metrics` endpoint (Prometheus) |
| P6 | No live task log endpoint (the README lists "task log UI remaining") | Add a per-task ring-buffer log handler with `GET /api/tasks/{id}/logs` (SSE) |

### 2.6 Frontend

| # | Finding | Location | Recommendation |
|---|---|---|---|
| F1 | Placeholder buttons: "View Logs", "More Options", and a notification bell that shows `alert('coming soon')` | [app.js:31, 185-186](file:///d:/YT/Crawler/frontend/scripts/app.js#L185-L186) | Implement them or remove them |
| F2 | Polling is hardcoded to 2000 ms and ignores the `polling_interval` setting | [app.js:283](file:///d:/YT/Crawler/frontend/scripts/app.js#L283) | Read it from `/api/settings`; pause polling when the tab is hidden (`visibilitychange`) |
| F3 | A 422 from `/api/crawl` (invalid URL) fails **silently** (no `task_id`, no message) | [app.js:66-80](file:///d:/YT/Crawler/frontend/scripts/app.js#L66-L80) | Check `res.ok` and show `detail` in a toast |
| F4 | No per-crawl options on the home form (only the URL) | `index.html` | Add an "Advanced" panel (pages, depth, delay, robots) |
| F5 | Notification permission is requested on page load (browsers penalize this) | app.js:22 | Ask on user action |
| F6 | The sidebar/header is duplicated across 5 HTML pages; all rendering uses `innerHTML` template strings | `pages/*.html` | Move shared layout into a JS module or a server-side template (Jinja2 is already a dependency); prefer `textContent` and DOM APIs |
| F7 | Status styling misses `Cancelled`, `CancellationRequested`, and `Queued` colors | app.js:133-137 | Use a single status→class map in `utils.js` |
| F8 | Theme is stored in both `localStorage` and server settings | — | Pick one source of truth |
| F9 | Accessibility: icon-only buttons lack `aria-label`; modal has no focus trap | — | Run an a11y pass (Lighthouse/axe) |
| F10 | No build step, no minification, no cache-busting | — | Add version query strings or hashed filenames |

### 2.7 CLI — `main.py`

| # | Finding | Recommendation |
|---|---|---|
| M1 | `--all-jobs` branch contains dead variables (`all_jobs`, `extractor_all`), re-imports `ITJobExtractor as IE`, and calls private `_extract_from_html`, `_deduplicate`, and `_is_it_job` | [main.py:310-326](file:///d:/YT/Crawler/main.py#L310-L326) → replace with `extractor.extract(response, it_only=not args.all_jobs)` |
| M2 | Redundant `import sys, asyncio` inside `run_server` | Remove |
| M3 | CLI does not call `validate_crawl_url` or normalize the URL | Validate it (allow private hosts behind a `--allow-private` flag) |
| M4 | No `--host`, `--port`, `--log-file`, or `--checkpoint` flags | Add them |
| M5 | Exit codes: a failed universal crawl still exits 0 | Return non-zero when 0 pages are crawled |
| M6 | Uses `argparse` + `print`, although `rich` is a dependency | Use `rich` for progress bars, or drop the dependency |
| M7 | CLI and server publish reports differently (the CLI writes directly; the server publishes atomically via tmp→rename) | Share a single `ReportPublisher` service |
| M8 | `--resume` in the CLI uses the global legacy checkpoint | Use a per-domain checkpoint |

### 2.8 Dependencies — `requirements.txt`

| # | Finding | Recommendation |
|---|---|---|
| R1 | **`dotenv>=0.9.9` is the wrong package** (the correct one is `python-dotenv`), and it is not imported anywhere | Replace with `python-dotenv` and actually use it for secrets |
| R2 | `openai`, `jinja2`, and `rich` are **not imported anywhere** in the code | Remove them (or use them on purpose, per M6/F6) |
| R3 | Only lower bounds (`>=`), no lock file, so builds are not reproducible | Use `pyproject.toml` + `uv`/`pip-tools` lock file |
| R4 | Test-only tools (`pytest`, `pytest-asyncio`, `playwright`, `pytest-playwright`) are mixed in with runtime deps | Split them into `requirements-dev.txt` / `[project.optional-dependencies]` |
| R5 | `uvicorn` lacks the `[standard]` extra (uvloop/httptools/websockets, needed for WebSocket/SSE live updates) | Use `uvicorn[standard]` |
| R6 | No Python version is declared | Declare `requires-python = ">=3.11"` |

### 2.9 Testing — `pytest.ini` & `tests/`

| # | Finding | Recommendation |
|---|---|---|
| T1 | `pytest.ini` has only `-p no:cacheprovider`, but `.pytest_cache/` exists anyway | Add `testpaths = tests`, `asyncio_mode = auto`, `markers = e2e, slow, network`, and `filterwarnings` |
| T2 | No tests for the orchestrator, URL queue, checkpoint, stages, extractors, exporters, or sitemap/robots parsers | Add unit tests with `respx`/a local `http.server` fixture site |
| T3 | No coverage measurement | Add `pytest-cov` with a CI threshold (e.g. 70%) |
| T4 | `tests/logs.txt` is committed to the test folder | Remove it and add it to `.gitignore` |
| T5 | No CI pipeline | Add GitHub Actions: lint (ruff), type-check (mypy/pyright), test |
| T6 | No linting/formatting config | Add `ruff` + `pre-commit` |

### 2.10 Documentation & Repo Hygiene

| # | Finding | Recommendation |
|---|---|---|
| H1 | README says the dashboard is "for local use" but the launcher binds `0.0.0.0` | Fix the code (S1), then update the docs |
| H2 | README lists `docs/plans/implementation_plan.md` etc. Verify they still exist and are current | Keep the structure section in sync |
| H3 | `IMPLEMENTATION_FOLLOW_UP_AUDIT.md` is in the repo root | Move it to `docs/reports/` |
| H4 | No license, CONTRIBUTING guide, CHANGELOG, or `.env.example` | Add them |
| H5 | No Dockerfile | Add a Dockerfile (Playwright base image) plus `docker-compose.yml` |
| H6 | Line endings are mixed (CRLF/LF in the same files) | Add a `.gitattributes` with `* text=auto eol=lf` |

---

## 3. Main Requirements to Implement (Prioritized)

### 🔴 P0 — Must-have (security & correctness)
1. **Authentication** on all `/api/*` routes, and bind to `127.0.0.1` by default (S1, S2).
2. **Full SSRF protection**: validate every fetched URL, every redirect hop, and the IP at connect time (S3, S4, S5).
3. **Global crawl concurrency limit** plus request rate limiting (S8).
4. **Fix requirements**: `python-dotenv`, remove unused packages, split dev deps, add a lock file (R1–R4).
5. **Secrets via environment** (`.env` + `.env.example`) instead of plaintext JSON (S6).
6. **Throttle task-progress persistence** (D1) and **back up corrupt JSON instead of overwriting it** (D5).

### 🟡 P1 — Should-have (architecture & UX)
7. **Split `server.py`** into routers, schemas, scheduler, and crawl runner (A1).
8. **Single config/defaults source** and orchestrator takes `CrawlerConfig` (A3, A5).
9. **Per-domain stage memory + status short-circuit + backoff** in the pipeline (C1–C3).
10. **SQLite persistence** for tasks, schedules, and settings, with retention (D2, D3).
11. **Live updates via SSE** plus a **task log viewer** (P2, P6, F1).
12. **Frontend error handling, configurable polling, advanced crawl options** (F2–F4).
13. **Report history per crawl** instead of overwriting by domain (D4).

### 🟢 P2 — Nice-to-have (quality & growth)
14. Test suite for engine/stages/extractors + coverage + CI (T2, T3, T5, T6).
15. Crawl scope controls: include/exclude patterns, subdomains (C10).
16. Stream pages to disk to reduce memory use (C7); incremental recrawl with ETag (C6).
17. Docker image, health/metrics endpoints (H5, P5).
18. Shared layout/templating, accessibility pass, status map (F6, F7, F9).
19. CLI cleanup: dead code, validation, exit codes, `rich` progress (M1–M6).

---

### Current verification corrections

The following items from the earlier implementation follow-up are already implemented in the current code and should not be treated as open defects:

- `GET /api/tasks?limit=<n>` exists with FastAPI validation and applies the limit after task enrichment.
- Manual tasks return `schedule_exists: false`; scheduled tasks return a boolean indicating whether the owning schedule exists.
- Automatic dispatch and Run Now claim the schedule before building the crawl request, avoiding the previously identified stale-request race.
- The server module disables reload by default. Reload is enabled only when `CRAWLMASTER_RELOAD` is explicitly set.

The following remain open or conditional:

- The CLI launcher still defaults to `0.0.0.0`, unlike the server module’s direct entry point.
- `get_active_domains()` counts only `Running` tasks, while other active-task checks include `Queued` and `CancellationRequested`.
- Cancellation is cooperative; a blocking third-party operation may continue until its timeout returns.
- Exact scheduler timing has implementation support but limited regression measurement.

## 4. Suggested Target Structure

```text
backend/
├── api/
│   ├── app.py              # FastAPI factory + lifespan + middleware (auth, CORS, headers)
│   ├── deps.py             # DI: managers, auth
│   ├── schemas.py          # Pydantic request/response models
│   └── routes/             # crawl, tasks, reports, schedules, settings, system, events (SSE)
├── core/
│   ├── defaults.py         # single source of default values
│   ├── config.py, models.py, pipeline.py
│   └── net/safe_transport.py  # SSRF-safe httpx transport (IP check at connect)
├── services/
│   ├── crawl_runner.py     # bounded worker pool + report publisher
│   ├── scheduler.py
│   ├── db.py               # SQLite (sqlmodel)
│   └── ...
└── ...
```

---

## 5. Additional Recommendations
- **Observability:** structured JSON logging with `task_id` in every log record (`contextvars`).
- **Politeness:** a configurable User-Agent with contact info, plus a global per-domain throttle.
- **Export formats:** add CSV/XLSX for contacts, and a sitemap.xml generated from crawl results.
- **Diffing:** compare two crawls of the same domain (new/removed pages, SEO changes). This depends on D4.
- **Plugin hooks:** let extractors register themselves (job, e-commerce, blog), turning the legacy job mode into a plugin.
