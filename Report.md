## Implementation status

### Completed

#### Phase 0 — Foundations and quick wins

Mostly completed:

- Python project configuration added.
- Runtime/dev dependencies separated.
- `.env` loading added.
- Repository hygiene and line-ending configuration added.
- Pytest markers/configuration added.
- Legacy IT-job crawler removed.

Still pending from Phase 0:

- `requirements.lock` or equivalent dependency lock file.
- Final dependency cleanup and reproducible-install verification.

#### Phase J — Legacy IT-job crawler removal

Completed:

- `job_extractor.py` removed.
- `JobListing` removed.
- IT-only configuration removed.
- Legacy job CLI path removed.
- Job-removal guard tests added.
- Rollback tag `pre-job-removal` exists.
- `CHANGELOG.md` exists.

#### Phase 1 — Security hardening

Partially completed.

Completed or substantially covered:

- Safe local server behavior.
- Authentication and session handling.
- Security headers.
- CORS/CSRF handling.
- Secret storage improvements.
- Basic crawl concurrency limits.
- Jina disabled by default.
- Security regression tests.

Still pending or deferred:

- Full SSRF protection at connection time.
- Redirect-by-redirect SSRF enforcement.
- DNS-rebinding protection.
- Complete per-IP/resource rate limiting.
- Complete response-size enforcement across all stages.

The S3 implementation was explicitly deferred by your decision.

#### Phase 2 — Persistence safety

Completed:

- Progress-write safety improvements.
- Task retention.
- Corrupt JSON preservation.
- Queued-task/domain accounting.
- Checkpoint cleanup improvements.

#### Phase 3 — Backend architecture

Completed:

- A5 — Centralized defaults.
- A3 — `CrawlOrchestrator` accepts `CrawlerConfig`.
- A4 — Crawl configuration values exposed and persisted.
- A6 — Cancellation modules renamed and separated.
- A1 — Server split into application, schemas, schedule utilities, routers, scheduler, and crawl runner.

Current A1 structure includes:

- `backend/api/app.py`
- `backend/api/deps.py`
- `backend/api/routes/`
- `backend/api/runtime.py`
- `backend/api/schemas.py`
- `backend/api/schedule_utils.py`
- `backend/services/scheduler.py`
- `backend/services/crawl_runner.py`
- Compatibility `backend/api/server.py`

Validation:

```text
96 passed, 5 deselected
```

Still pending:

- A2 — Remove thread-per-crawl execution.
- A7 — Fully wire dependency injection and remove import-time manager singletons.
- A8 — Centralize runtime/event-loop policy.
- A10 — Structured error codes and detailed crawl error reporting.

There are still runtime-policy references in `main.py` and `crawl_runner.py`, so A8 is not complete.

### Not yet implemented

#### Phase 4 — Crawl-engine improvements

Pending:

- Stage memory.
- HTTP status-aware fallback.
- Retry/backoff policy.
- Shared domain rate limiter.
- Structured failed-URL attempts.
- Conditional requests and content hashing.
- JSONL streaming/memory reduction.
- Platform detector registry.
- Improved robots policy.
- Scope/include/exclude controls.

#### Phase 5 — SQLite and report history

Pending:

- SQLite migration.
- Repository/database layer.
- Report history.
- Multi-run report retention.
- Migration rollback path.

#### Phase 6 — API redesign

Pending:

- Typed response models.
- API versioning.
- Pagination/filtering improvements.
- Health and readiness endpoints.
- SSE events.
- Task log streaming.

#### Phase 7 — Frontend

Partially completed:

- **Slice 1 (F3 — Improved API error feedback):** Completed.
  - Central `apiFetch` in `utils.js` handles envelope parsing, throws typed `ApiError`, and redirects 401 to `/login`.
  - Accessible `showToast` / `toast` notification system with container and auto-dismiss.
  - Form field error helpers (`setFieldError`, `clearFieldError`, `clearFormErrors`).
  - Home crawl form, schedules, reports, settings, and crawls pages updated to use `apiFetch` and `showToast` instead of raw `alert()`.
  - Deduplicated `showToast` definitions across all scripts.
  - Form validation with `novalidate` for inline error feedback.
  - E2E Playwright tests added for 422 error display, red toast notification, and 401 redirect.

Pending:

- Slice 2: Configurable polling and visibility handling (F2).
- Slice 3: Replace placeholders and add crawl options (F1, F4, F5).
- Slice 4: Shared layout, accessibility, and frontend security cleanup (F6, F7, F8, F9, F10).


#### Phase 8 — CLI cleanup

Pending:

- Final CLI validation and exit-code work.
- Shared CLI report publishing.
- Remaining CLI cleanup.

#### Phase 9 — Testing, lint, and CI

Partially completed:

- Unit and API tests exist.
- E2E tests exist.
- Current non-e2e suite passes.

Pending:

- Coverage gate.
- Ruff/lint enforcement.
- Type checking.
- CI matrix.
- Full manual Playwright validation.

#### Phases 10 and 11

Not started:

- Final documentation and deployment work.
- Docker/deployment guidance.
- Metrics and extra export formats.
- Diffing and plugin hooks.

## Overall status

The project is currently through most of Phase 3.

The next planned implementation item is:

```text
Phase 3 — A2: remove thread-per-crawl execution
```

Before beginning Phase 4, A2, A7, A8, and A10 should be completed and validated.