# CrawlMaster Implementation Execution Guide

**Source plan:** [IMPLEMENTATION_PLAN_FROM_ANALYSIS.md](../plans/IMPLEMENTATION_PLAN_FROM_ANALYSIS.md)

## Purpose

This report provides the recommended implementation order for the full plan. Work should proceed in small, verifiable steps so the universal crawler remains usable throughout the migration.

## Required permission rule

**After every implementation step, stop and request user permission before starting the next step.**

Each step must first be validated with the checks listed below it. Do not combine multiple numbered steps into one implementation session unless the user explicitly authorizes that combination.

## Recommended execution order

### Step 0 — Establish the baseline

Implement first:

- Record the current Git status and existing user changes.
- Run compilation and the available test suite.
- Confirm the current CLI, dashboard, scheduler, and universal crawl entry points.
- Create a short baseline record of failures or unavailable tooling.

Validate with `compileall`, tests, and `git diff --check`.

**Permission gate:** request approval before Phase 0 changes.

### Step 1 — Phase 0: foundations and quick wins

Implement in this order:

1. Dependency and packaging cleanup: `pyproject.toml`, runtime/dev separation, Python version, and lock file.
2. Repository hygiene: empty modules, stray logs, `.gitignore`, `.gitattributes`, and documentation locations.
3. Pytest configuration and test markers.

Validate installation, imports, compilation, and test collection before continuing.

**Permission gate:** request approval before starting Phase J.

### Step 2 — Phase J: remove the legacy IT-job crawler

This is the required scope-reduction phase and must happen before broad refactoring.

Implement in this order:

1. Create the rollback point and verify there are no external `--mode jobs` consumers.
2. Remove `job_extractor.py`, `JobListing`, and IT-only configuration.
3. Remove the job CLI path, job-only flags, and job output functions.
4. Re-form the remaining CLI around only `crawl` and `server`.
5. Update README, changelog, terminology, and compatibility notes.
6. Add removal guard tests and verify universal crawl/checkpoint compatibility.

Validate with static searches, compilation, tests, CLI help, a small universal crawl, and a dashboard smoke test.

**Permission gate:** request approval before Phase 1 security work.

### Step 3 — Phase 1: security hardening

Implement in this order:

1. Safe bind address and explicit host/port handling.
2. Authentication and authorization.
3. Complete SSRF protection and redirect/IP-at-connect checks.
4. Secret handling through environment configuration.
5. Concurrency limits, security headers, CORS/CSRF policy, and third-party disclosure controls.

Validate with security-focused unit tests and local API checks before exposing the server beyond loopback.

**Permission gate:** request approval before persistence changes.

### Step 4 — Phase 2: persistence safety

Implement in this order:

1. Throttle progress writes.
2. Protect corrupt JSON from silent overwrite.
3. Add task retention and checkpoint path cleanup.
4. Correct active-task/domain accounting.

Validate restart behavior, cancellation persistence, corruption handling, and concurrent updates.

**Permission gate:** request approval before backend refactoring.

### Step 5 — Phase 3: backend refactor and configuration

Implement in this order:

1. Introduce one source of truth for defaults and crawler configuration.
2. Extract the crawl runner and scheduler services.
3. Split API routes and schemas from `server.py`.
4. Replace import-time singletons with application lifespan/dependency wiring.
5. Preserve API behavior with regression tests.

Validate imports, startup/shutdown, scheduled runs, manual runs, cancellation, and API compatibility after each extraction.

**Permission gate:** request approval before crawl-engine changes.

### Step 6 — Phases 4 and 5: crawl engine, database, and report history

Implement Phase 4 first:

1. Per-domain stage memory.
2. HTTP status handling and retry/backoff.
3. Shared domain rate limiting and structured failure details.
4. Crawl scope and robots policy improvements.
5. Memory reduction and conditional-fetch improvements.

Then implement Phase 5:

1. SQLite schema and migration path.
2. Task/schedule/settings repository layer.
3. Report history and latest-report lookup.
4. Retention and rollback validation.

Validate crawl output compatibility before and after the storage migration.

**Permission gate:** request approval before API/frontend work.

### Step 7 — Phases 6 and 7: API and frontend

Implement Phase 6 first:

1. Typed response models and API versioning.
2. Pagination/filtering using the existing task limit behavior.
3. Health endpoint and task logs.
4. SSE/live progress only after the basic API contract is stable.

Then implement Phase 7:

1. Correct HTTP error feedback.
2. Configurable polling and visibility handling.
3. Replace placeholders and add crawl options.
4. Shared layout, accessibility, and frontend security cleanup.

Validate with API tests and browser regression tests after each frontend slice.

**Permission gate:** request approval before CLI and quality work.

### Step 8 — Phases 8 and 9: CLI, testing, lint, and CI

Implement in this order:

1. Finish CLI validation, flags, exit codes, and shared report publishing.
2. Add crawler/stage/extractor/exporter tests.
3. Add coverage measurement, linting, type checking, and CI.
4. Run the complete test matrix on supported Python versions.

**Permission gate:** request approval before deployment/documentation work.

### Step 9 — Phases 10 and 11: packaging, deployment, and extras

Implement in this order:

1. Update README, changelog, `.env.example`, and OpenAPI documentation.
2. Add Docker and deployment guidance.
3. Add health/metrics, export formats, diffing, and plugin hooks only after the core is stable.

Validate a clean installation from the documented instructions and perform a final security and release review.

## Final release gate

Release only after:

- Every completed step has its validation evidence.
- No step was started without explicit permission after the preceding step.
- The IT-job removal guard passes.
- Universal crawl, dashboard, schedules, cancellation, reports, and restart behavior pass regression checks.
- Deferred findings are documented with an owner or reason.
