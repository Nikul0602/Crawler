# Implementation Follow-up Audit

**Date:** 2026-10-03  
**Scope:** Verification of the six follow-up concerns identified during the review of `docs/plans/Refined-Plan.md` against the current implementation.

## Implementation update

All six findings have now been implemented:

- Manual tasks return a boolean `schedule_exists` value and `/api/tasks` supports an optional validated `limit`.
- Automatic dispatch and Run Now build crawl requests from the atomically claimed schedule.
- Scheduler wake handling and future-deadline timing coverage were strengthened.
- Async network/browser stages and discovery operations now observe cancellation; synchronous Scrapling work uses bounded timeouts and best-effort cleanup.
- Production reload is disabled by default and can be enabled explicitly with the development-only `--reload` option.
- Regression tests cover API limits, cancellation, timing, stale edits, and reload defaults.

The complete suite now passes: **80 passed** with the Windows permissions required by Playwright.

## Executive conclusion

The core schedule, crawl, cancellation, and dashboard behavior is implemented and the current test suite passes. The remaining findings are a mixture of one small API contract mismatch, optional API/performance work, missing regression coverage, and deployment/cancellation hardening.

The most important correctness issue is the stale-request race during concurrent schedule edits. The `schedule_exists` value also needs alignment with the original API contract if that contract is still authoritative. The other findings do not mean the feature is absent; they identify behavior that is either only partially proven or dependent on deployment requirements.

## Validation evidence

- `python -m pytest tests/ -q`: **73 passed** when browser tests are run with the required Windows permissions.
- `python -m compileall -q backend main.py`: passed.
- `git diff --check`: passed.
- The original audit was diagnostic; the implementation update above records the subsequent fixes.

## Findings summary

| Finding | Current status | Is a code change required now? | Priority |
|---|---|---:|---:|
| Manual task `schedule_exists` contract | Implemented with a contract mismatch | Yes, if the original API contract is retained | Medium |
| `GET /api/tasks?limit=5` | Not implemented as a backend option; UI caps client-side | Optional; useful for API efficiency | Low |
| Scheduler timing measurement | Scheduler wake/deadline logic exists; exact timing is not regression-tested | Add a timing integration test | Medium |
| Third-party cancellation | Cooperative cancellation exists; stage-level immediate stop is not guaranteed | Required only for stronger cancellation guarantees | High for production reliability |
| Production reload mode | Development reload remains enabled in the server entry point | Yes before production deployment | High for production |
| Concurrent schedule edit race | Atomic claiming exists, but the crawl request can be built from an old snapshot | Yes for strict correctness | High |

## 1. Manual task `schedule_exists` value

:codex-annotation{index="1"}

### Current implementation

`backend/api/server.py` enriches task records in `GET /api/tasks`:

- Manual task (`schedule_id` is absent): `schedule_exists` is currently `None`.
- Orphaned scheduled task: `schedule_exists` is `False`.
- Existing scheduled task: `schedule_exists` is `True`.

The current API test intentionally expects `None` for manual tasks. However, the earlier feature contract specified `schedule_exists: false` for manual tasks.

### Assessment

This does not currently break the dashboard because the frontend primarily uses `schedule_id`, `schedule_enabled`, and `schedule_state`. It is nevertheless an API contract inconsistency and can confuse API consumers that expect a boolean.

### Recommended solution

If the original contract remains the source of truth:

1. Return `False` for manual tasks.
2. Keep `True` for tasks linked to an existing schedule.
3. Keep `False` for orphaned schedule references.
4. Update the API test to assert `False` for manual tasks.
5. Document that `schedule_exists` is always boolean and that `schedule_state` distinguishes `manual`, `active`, `paused`, and `orphaned`.

If the refined contract deliberately uses `None` to mean “not applicable,” no code change is necessary, but the original plan must be updated to document that decision.

## 2. Optional `GET /api/tasks?limit=5`

:codex-annotation{index="2"}

### Current implementation

`GET /api/tasks` currently returns all enriched tasks and does not expose a `limit` query parameter. The dashboard instead applies a client-side five-row cap when rendering recent crawls:

```javascript
tasks.slice(0, RECENT_CRAWLS_LIMIT)
```

Therefore, the “keep five recent crawls” UI behavior exists, but the backend API contract `GET /api/tasks?limit=5` does not.

### Assessment

This is not a current functional bug for the dashboard. It becomes a performance concern as the task history grows, and it is a missing API capability if external consumers rely on the earlier plan.

### Recommended solution

Add an optional validated query parameter:

```python
limit: int | None = Query(default=None, ge=1, le=1000)
```

Apply it after task enrichment so schedule state fields remain correct. Add API tests for:

- no limit: all tasks are returned;
- `limit=5`: at most five tasks are returned;
- invalid limits: FastAPI returns validation errors.

Do not replace the full task fetch used for global dashboard statistics unless the statistics are also intentionally changed to cover only the five recent tasks.

## 3. Scheduler timing is implemented but not fully measured

:codex-annotation{index="3"}

### Current implementation

The scheduler already has the relevant mechanisms:

- `ScheduleManager.get_next_due_at()` identifies the next due schedule.
- The scheduler waits until the next deadline rather than polling continuously.
- The wait is bounded by `MAX_SLEEP_SECONDS = 60.0`.
- Schedule changes wake the scheduler through `notify_change()`.
- Shutdown wakes the scheduler and the application waits for it to stop.

There is a scheduler wake/shutdown test, but it does not verify that a future schedule is dispatched close to its requested time.

### Assessment

The scheduling logic is present. The missing part is measurable regression coverage, so timing drift or a future change to wake-up behavior could go unnoticed.

### Recommended solution

Add an integration test that:

1. Creates a schedule due a short time in the future, such as one to three seconds.
2. Records the actual dispatch timestamp.
3. Asserts dispatch occurs within a documented tolerance, for example no more than three seconds late.
4. Edits or creates a schedule while the scheduler is sleeping and confirms that the scheduler wakes and uses the new deadline.
5. Confirms shutdown completes without waiting for the full sleep interval.

To avoid flaky CI behavior, use an injectable clock or a scheduler test interval where practical, and use a tolerance rather than asserting exact wall-clock equality.

## 4. Third-party cancellation remains cooperative

:codex-annotation{index="4"}

### Current implementation

Cancellation infrastructure already exists:

- `backend/services/cancellation.py` stores cancellation events and worker references.
- The API requests cancellation when a task is cancelled or deleted.
- Crawl workers run in a thread and receive a cancellation event.
- `CrawlOrchestrator` checks the event at multiple crawl stages.
- `CrawlPipeline` checks cancellation before continuing through stages.

The remaining limitation is that a blocking third-party HTTP or browser operation may not observe the event until that operation returns or its timeout expires. The current design does not forcibly terminate arbitrary third-party calls.

### Assessment

Cancellation is implemented, but it is cooperative rather than an immediate hard stop. This is expected for safe Python cancellation, but it does not yet prove that every browser/network stage stops promptly.

### Recommended solution

If prompt cancellation is a production requirement:

1. Audit every implementation under `backend/stages/`.
2. Pass bounded timeouts and the cancellation event into every supported HTTP/browser operation.
3. Check cancellation before and after each blocking stage.
4. Close browser pages, browser contexts, clients, and sessions in cancellation/finally paths.
5. Record a terminal state such as `Cancelled` or `CancellationTimedOut` when a third-party call exceeds the cancellation grace period.
6. Add an integration test that cancels a running crawl and verifies worker exit, resource cleanup, and terminal task state.

Hard-killing the process or thread should not be the default solution because it can leak resources or corrupt shared state. Cooperative cancellation plus bounded timeouts is the safer design.

## 5. Production reload mode remains risky

:codex-annotation{index="5"}

### Current implementation

The server entry point starts Uvicorn with `reload=True`. The application also uses process-local coordination such as `global_claim_lock`, and the JSON-backed task and schedule stores are not designed for multiple independent worker processes.

### Assessment

Reload mode is useful during development, but it can restart the process while a scheduler or crawl is active. In production, reload behavior can interrupt jobs and can create duplicate scheduler instances if deployment settings are changed carelessly.

This is a deployment risk rather than a failure of the core feature tests.

### Recommended solution

Use separate development and production startup behavior:

- Development: `reload=True` may be enabled intentionally.
- Production: use `reload=False` and one worker while JSON storage and process-local locks remain in use.
- If multiple workers are required, migrate task/schedule state and claims to a transactional shared store such as SQLite with proper transactions or another supported database, then run only one scheduler leader.

Make reload an explicit development-only option, such as a CLI flag or environment setting, and document the production command accordingly.

## 6. Concurrent schedule edit can produce a stale crawl request

:codex-annotation{index="6"}

### Current implementation

The scheduler and Run Now path both use atomic claiming, which correctly prevents duplicate dispatch. However, both paths currently build the crawl request from a schedule snapshot before the atomic claim completes.

If a user edits the schedule between that initial read and the claim, the task may be created with the old URL or old crawl settings even though the schedule now contains new values.

### Assessment

Atomic claiming solves duplicate execution, but it does not by itself solve stale configuration. This is a real correctness gap for concurrent edit/run scenarios.

### Recommended solution

Change both dispatch paths to use the claimed schedule as the source of truth:

1. Identify the schedule ID and task ID without building the final crawl request.
2. Acquire the shared claim lock and perform `atomic_claim`.
3. Read the schedule returned by the successful claim, or re-read it immediately while still protected by the lock.
4. Build and validate the crawl request from that claimed/latest record.
5. Create the crawl task using that request.
6. If request validation fails, roll back the claim or mark the schedule invalid using the existing invalid-schedule behavior.

Add a concurrency regression test that pauses dispatch after its first schedule read, edits the schedule, resumes dispatch, and verifies that the created crawl uses the claimed/latest URL and options.

## Recommended implementation order

1. Fix or formally document the `schedule_exists` contract.
2. Fix the stale-request race and add its concurrency test.
3. Make reload development-only before production deployment.
4. Add scheduler timing and cancellation integration tests.
5. Add the optional `limit` query parameter if API scalability or external consumers require it.
6. Audit individual third-party stages if cancellation must stop long-running browser/network operations within a strict deadline.

## Final decision

The current implementation is not missing all of the reviewed features. The core behavior is present and the test suite is green. It is suitable for continued development, but it should not be declared fully complete for production until the stale schedule-edit race is fixed and production reload behavior is separated from development behavior.

The `limit=5` endpoint and exact scheduler timing test are completeness/performance improvements. The stage-level cancellation work is conditional on the required cancellation guarantee. The `schedule_exists` item is a small contract decision that should be resolved explicitly rather than left ambiguous.
