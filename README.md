# CrawlMaster

<p align="center">
  <img src="frontend/assets/logo.png" alt="CrawlMaster logo" width="280">
</p>

CrawlMaster is a Python website crawler with a FastAPI dashboard. It supports full-site content crawling, report browsing, one-time scheduled crawls, settings management, task monitoring, and cooperative crawl cancellation.

## Current system

The project has two execution modes:

1. **CLI crawler** — crawl a website from the terminal and write Markdown/JSON output.
2. **Web dashboard** — start and monitor crawls, inspect reports, manage schedules, and update crawler defaults.

The crawler uses a six-stage fallback pipeline:

| Stage | Fetch strategy |
|---|---|
| 1 | Crawl4AI / headless browser |
| 2 | Scrapling / browser and stealth fetching |
| 3 | Jina Reader proxy |
| 4 | curl-cffi TLS impersonation |
| 5 | curl-cffi rotated profiles |
| 6 | Plain HTTPX |

## Architecture

```text
CLI / Dashboard
      |
      v
FastAPI API + lifespan scheduler
      |
      +-- TaskManager -------- data/tasks.json
      +-- ScheduleManager ---- data/schedules.json
      +-- SettingsManager ---- data/settings.json
      +-- ReportManager ------ output/<domain>/
      +-- CancellationRegistry / WorkerRegistry
      |
      v
CrawlOrchestrator
      |
      +-- robots and sitemap discovery
      +-- navigation and link discovery
      +-- concurrent page queue
      +-- content/contact/meta extraction
      +-- Markdown, JSON, summary exports
```

## Repository structure

```text
Crawler/
├── .gitignore                      Ignore rules for local/generated files
├── .github/workflows/ci.yml        CI checks (tests and gitleaks secret scan)
├── LICENSE                         Apache License 2.0
├── SECURITY.md                     Vulnerability reporting and secret boundaries
├── CONTRIBUTING.md                 Contribution guide and check commands
├── .dockerignore                   Docker build context exclusions
├── Dockerfile                      Container image (Playwright Chromium base)
├── docker-compose.yml              Self-hosted Docker Compose configuration
├── main.py                         CLI and dashboard entry point
├── pyproject.toml                  Package metadata, pytest config, and dev dependencies
├── requirements.txt                Runtime dependencies
├── backend/                        Python application package
│   ├── api/                        FastAPI routes and worker lifecycle
│   ├── core/                       Config, models, and fallback pipeline
│   ├── crawler/                    Queue, orchestration, and checkpoints
│   ├── discovery/                  Robots, sitemaps, links, and navigation
│   ├── extraction/                 Content, contacts, and metadata
│   ├── exporters/                  Markdown and JSON exporters
│   ├── services/                   Tasks, schedules, settings, reports,
│   │                               storage, cancellation, and URL validation
│   └── stages/                     Individual fetch implementations
├── frontend/                       Static dashboard UI
│   ├── pages/                      Dashboard HTML pages
│   ├── scripts/                    Page and shared JavaScript
│   ├── styles/styles.css           Shared dashboard styles
│   └── assets/logo.png             Dashboard logo
├── tests/                          Pytest test suite
│   ├── conftest.py                 Shared test configuration
│   └── test_*.py                   Unit and service tests
├── docs/                           Project plans and implementation reports
│   ├── plans/
│   │   ├── implementation_plan.md  Detailed implementation plan
│   │   └── execution_plan.md       Current execution sequence
│   └── reports/
│       ├── IMPLEMENTATION_SUMMARY.md
│       ├── IMPLEMENTATION_AUDIT_AND_FIXES.md
│       └── REMAINING_WORK_ENVIRONMENTS.md
```

The following paths are created locally at runtime and are intentionally excluded
from GitHub:

```text
├── data/                           Task, schedule, settings, and checkpoints
├── output/                         Generated crawl reports
├── crawl_state.json                CLI checkpoint state
├── venv/                           Local Python virtual environment
└── .pytest_cache/                  Local pytest cache
```

## Installation

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
python -m playwright install chromium
```

For runtime-only dependencies, `pip install -r requirements.txt` is also
available. For browser-based stages, install the browser runtime if required:

```powershell
crawl4ai-setup
```

### Docker

Requires `CRAWLMASTER_TOKEN` set in `.env` or your shell environment:

```powershell
docker compose up -d --build
```

The container binds to `127.0.0.1:8000`, runs as a non-root user, mounts
`./data` and `./output`, and exposes a `/healthz` healthcheck. Stop it with:

```powershell
docker compose down
```

## Security and deployment

The dashboard binds to `127.0.0.1:8000` by default. To bind to another
interface, set `CRAWLMASTER_TOKEN` and pass an explicit `--host` and `--port`;
non-loopback startup is refused without authentication. API requests accept
`Authorization: Bearer <token>` or an opaque `HttpOnly` session cookie (with
`Secure` enabled automatically over HTTPS or when `CRAWLMASTER_COOKIE_SECURE=1`).
Login attempts are rate-limited (`LOGIN_REQUESTS_PER_MINUTE`, default `10`).
Configure allowed cross-origin clients with `CRAWLMASTER_CORS_ORIGINS` rather
than using a wildcard.

Crawl targets and redirect destinations are checked against private, loopback,
link-local, reserved, and metadata addresses. Redirect and DNS-rebinding edge
cases should still be verified before exposing the service to untrusted users.
Jina is disabled by default; when enabled, the target URL is sent to the Jina
Reader service. Configure `JINA_API_KEY` and `CRAWLMASTER_SECRET_KEY` through
the environment (`.env`), not in `data/settings.json`, and do not commit
`data/`, `output/`, checkpoints, task history, schedules, settings, or API keys.

Cancellation is cooperative and depends on finite network/browser timeouts.
The built-in scheduler runs in-process and should be treated as single-process
unless a durable scheduler or queue is introduced.

See [SECURITY.md](SECURITY.md) for vulnerability reporting and security
boundaries.

## CLI usage

### Universal website crawl

```powershell
python main.py https://example.com
python main.py https://example.com --max-pages 100 --max-depth 3
python main.py https://example.com --max-time 10 --concurrent 5 --delay 0.5
python main.py https://example.com --resume
python main.py https://example.com --format json
```

Important universal options:

| Option | Default | Meaning |
|---|---:|---|
| `--max-pages` | `200` | Maximum successfully crawled pages |
| `--max-discovered-urls` | `1000` | Maximum discovered/enqueued URLs |
| `--max-depth` | `5` | Maximum link depth |
| `--max-time` | `30` | Time budget in minutes |
| `--delay` | `1.5` | Delay between request starts |
| `--concurrent` | `3` | Concurrent page workers |
| `--no-robots` | off | Ignore robots.txt restrictions |
| `--resume` | off | Resume a checkpoint |
| `--output` | `./output` | Report output directory |
| `--format` | `markdown json` | Output formats |

The former IT-job mode was removed in v0.1.0. Use the normal website crawl mode;
career pages that expose JSON-LD continue to have that data captured in
`pages[].structured_data[]`.

### Recipes

Extract JSON-LD job postings from a crawl report:

```powershell
python -c "import json, sys; d=json.load(open(sys.argv[1], encoding='utf-8')); print([x for p in d['pages'] for x in p.get('structured_data', []) if x.get('@type') == 'JobPosting'])" output/example.com/data.json
```

## Dashboard

Start the dashboard:

```powershell
python main.py --mode server
```

Open `http://localhost:8000`.

| Route | Purpose |
|---|---|
| `/` | Public home page highlighting features, pipeline, and security |
| `/dashboard` | Start crawls and view dashboard statistics |
| `/crawls` | Filter tasks, inspect status, cancel, and re-run crawls |
| `/reports` | Browse reports, pages, contacts, SEO, and downloads |
| `/schedules` | Create, edit, delete, and run one-time scheduled crawls (`Asia/Kolkata` timezone) |
| `/settings` | Configure crawler defaults, stages, theme, and maintenance |

## Crawl lifecycle and cancellation

Dashboard crawls receive a task ID. Task metadata is persisted to `data/tasks.json`, while active worker and cancellation state are held by the server process.

Task states include:

```text
Queued
Running
CancellationRequested
Cancelled
Completed
Failed
```

Cancel a task:

```text
POST /api/tasks/{task_id}/cancel
```

Cancellation is cooperative. The cancellation event stops queue expansion and new page work at orchestrator checkpoints. A third-party browser or network operation already in progress may continue until its timeout.

Deleting an active schedule requires cancellation:

```text
DELETE /api/schedules/{schedule_id}?cancel_active=true
```

The response may be `202` while the active crawl is stopping.

## Runtime data and outputs

Runtime data is ignored by Git through `data/` in `.gitignore`.

```text
data/
├── tasks.json                 Task history and request snapshots
├── schedules.json             One-time schedule definitions (`Asia/Kolkata` timezone)
├── settings.json              Local crawler/UI settings
└── checkpoints/
    └── <task_id>.json         Task-specific crawl checkpoints
```

The dashboard uses task-specific checkpoints. The standalone CLI writes per-domain checkpoints under `data/checkpoints/cli_<domain>.json` and automatically migrates any matching legacy root `crawl_state.json`.

Completed reports are published under:

```text
output/<domain>/
├── data.json                  Full WebsiteReport export
├── report.md                  Human-readable report
└── summary.json               Lightweight listing metadata
```

Temporary report directories use `_tmp_<task_id>`. Cancelled crawls should not replace a previous completed report.

## API summary

### Tasks and crawls

```text
POST   /api/crawl
GET    /api/tasks
GET    /api/tasks/{task_id}
GET    /api/status/{task_id}
POST   /api/tasks/{task_id}/cancel
POST   /api/tasks/{task_id}/rerun
DELETE /api/tasks/{task_id}
```

### Reports

```text
GET    /api/reports
GET    /api/reports/{domain}
GET    /api/reports/{domain}/pages?offset=0&limit=25&query=
GET    /api/reports/{domain}/download?format=json|markdown|csv
DELETE /api/reports/{domain}
```

### Schedules

```text
GET    /api/schedules
POST   /api/schedules
PUT    /api/schedules/{schedule_id}
DELETE /api/schedules/{schedule_id}
POST   /api/schedules/{schedule_id}/toggle
POST   /api/schedules/{schedule_id}/run-now
```

### Settings and maintenance

```text
GET    /api/settings
PUT    /api/settings
POST   /api/settings/reset
GET    /api/system/storage
POST   /api/system/clear-checkpoint
DELETE /api/system/checkpoints/{task_id}
```

## Testing

Run the offline test suite (matching CI) from the activated virtual environment:

```powershell
python -m compileall -q backend tests
pytest -m "not network"
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for contributor setup and PR guidelines.

## Current limitations

- Full cancellation behavior inside every third-party network/browser stage is still being completed.
- Redirect and DNS-rebinding SSRF protection requires additional verification before untrusted multi-user exposure.
- The Crawls page still has task log/options UI work remaining.
- Authentication is optional on loopback (`127.0.0.1`) and required when binding to a non-loopback host via `CRAWLMASTER_TOKEN`.
- Browser and full-pipeline smoke testing requires installed Playwright/crawler runtimes.

## License

Copyright (c) 2026 Nikul Prajapati. All rights reserved.

No license is granted for copying, distributing, modifying, selling, or otherwise using this project. A README notice does not replace a formal license or transfer copyright ownership.
