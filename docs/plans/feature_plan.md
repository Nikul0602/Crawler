# CrawlMaster — Feature Implementation Plan
## Topics: Schedule Status Visibility · Crawls Page Filtering · Dashboard 5-Recent Cap

**Verified against current codebase** — every file, function, and field confirmed by direct inspection.

---

## Exact Behaviour Specification (Ground Truth)

### Schedules Page
| Schedule State | Pill Tab | Row Shows | Last Run Status Badge | Active Crawl Indicator |
|---|---|---|---|---|
| Enabled + no active run | **Active** tab | Normal row | last_run_status badge | None |
| Enabled + run in progress (Running/Queued) | **Active** tab | Row + 🔄 "Running Now" badge | last_run_status: "Running" | `running-now` badge |
| Disabled (paused) + no active run | **Paused** tab | Normal row | last_run_status badge | None |
| Disabled (paused) + had a run in progress when paused | **Paused** tab | Row + 🔄 "Running Now" badge | last_run_status: "Running" | `running-now` badge; no new automatic runs |

> **Critical Rule**: The schedule toggle determines the schedule tab. Enabled schedules appear in Active; disabled schedules appear in Paused. An active crawl may show a running badge in either tab. The toggle controls future automatic dispatches and Crawls-page visibility; it does not cancel an already-running worker.

## Mandatory Corrections Before Implementation

The following five issues must be resolved before executing the changes below. They are based on the required behavior and the current one-time schedule implementation.

### Issue 1 — Active and Paused tab rules must follow the schedule toggle

**Problem:** The later plan currently places a paused schedule with an active crawl in the Active tab by using `enabled || has_active_run`. The requirement is that the schedule's toggle determines its tab:

- `enabled == true` → Active tab
- `enabled == false` → Paused tab

An active crawl may show a running badge in either tab, but it must not move a paused schedule into the Active tab.

**Solution:** Keep tab filtering based only on `enabled`:

```javascript
if (currentFilter === 'active') return schedule.enabled;
if (currentFilter === 'paused') return !schedule.enabled;
return true;
```

Use the same rule for the counters. Use `has_active_run` only for the running indicator and status text.

**Acceptance criteria:** Pausing a schedule moves its row to Paused immediately, even when its existing crawl is still running. Resuming moves the row back to Active.

### Issue 2 — Crawls-page visibility must match the pause requirement

**Problem:** The current plan always shows Running/Queued scheduled tasks when their parent schedule is paused. The requested behavior is that a scheduled task is temporarily removed from the Crawls page while its schedule is paused and becomes visible again after the schedule is resumed.

**Solution:** Define this as a presentation rule, separate from worker execution:

```javascript
const isManual = !task.schedule_id;
const scheduleIsEnabled = task.schedule_enabled === true;
const isOrphaned = task.schedule_state === 'orphaned';
const isVisible = isManual || scheduleIsEnabled || isOrphaned;
```

Apply this rule to all scheduled tasks on the Crawls page. Pausing hides the task from that page but does not silently cancel or suspend the running worker. Actual worker suspension would require a separate cancellation/checkpoint feature.

**Acceptance criteria:** A scheduled task is hidden while its valid parent schedule is paused, remains stored in task history, and reappears after the schedule is enabled again. Manual and orphaned tasks remain visible.

### Issue 3 — `Run Now` currently deletes one-time schedules

**Problem:** `backend/api/server.py` currently deletes a one-time schedule after `POST /api/schedules/{id}/run-now`. That prevents the schedule page from showing the schedule and its active task.

**Solution:** Do not delete the schedule after Run Now. After the atomic claim:

1. Keep the schedule record.
2. Set `last_task_id` to the created task ID.
3. Set `last_run_at` to the dispatch time.
4. Set `last_run_status` to `Running`.
5. Set `next_run_at` to `None` for a one-time schedule.
6. Store `automatic_dispatched` so the scheduler cannot dispatch the automatic occurrence again.
7. Start the worker and return the task ID.

`GET /api/schedules` must calculate `has_active_run` from the linked task status. Run Now is an explicit manual action and is allowed for a paused schedule; it must not change `enabled` or trigger future automatic dispatches. A second Run Now request must return `409` while the linked task is active.

**Acceptance criteria:** Clicking Run Now leaves the schedule in its current Active/Paused tab and shows the linked crawl as active. The schedule is removed only when the user explicitly deletes it.

### Issue 4 — Automatic one-time execution must retain the schedule

**Problem:** The scheduler path currently deletes one-time schedules after claiming them. This can remove the schedule before the task finishes.

**Solution:** In `_schedule_checker_loop`, claim the schedule atomically and dispatch the task without deleting the schedule. For a one-time schedule, persist `next_run_at = None` and `automatic_dispatched = true` before starting the worker. The due-query must ignore schedules that have already been automatically dispatched.

When the worker finishes, update `last_run_status` to `Completed`, `Failed`, or `Cancelled`, but retain the schedule row so the user can inspect and delete it manually.

**Acceptance criteria:** A one-time schedule runs exactly once, remains visible while running, receives a terminal status after completion, and never runs again on later scheduler ticks.

### Issue 5 — Resume behavior must be explicitly defined

**Problem:** The plan says a paused schedule can be resumed but does not define what happens to an existing active or completed task. The current toggle only enables or disables future scheduling; it does not resume a cancelled worker.

**Solution:** Define resume as a schedule-state operation, not worker resurrection:

- Pausing sets `enabled = false`; it prevents future automatic dispatches and hides linked tasks from the Crawls page.
- An already-running worker continues unless the user explicitly cancels it.
- Resuming sets `enabled = true`; linked active tasks become visible again on the Crawls page.
- Resuming does not start a duplicate task and does not restart a completed, failed, or cancelled task.
- A one-time schedule whose task has already been dispatched cannot be re-run by toggling. The user must create a new schedule or use an explicitly supported rerun action.

**Acceptance criteria:** Toggle operations are idempotent, do not create duplicate tasks, and clearly distinguish schedule enablement from crawl-worker cancellation or restart.

These five corrections override contradictory filters, examples, edge cases, and acceptance criteria later in this document.

### Issue 6 — Scheduler and Run Now can create duplicate tasks

**Problem:** The scheduler and the Run Now endpoint can act on the same schedule at nearly the same time. Creating a task before claiming the schedule can leave duplicate or orphaned task records when the second claim fails.

**Solution:** Introduce one atomic schedule-dispatch claim operation protected by the schedule store lock. It must:

1. Reload the schedule from storage.
2. For automatic claims, reject disabled, `automatic_dispatched`, or already-running schedules. For an explicit Run Now claim, allow a disabled schedule but never change its `enabled` value.
3. Check for an existing active task linked to the schedule.
4. Record the new task ID, `last_run_at`, and `last_run_status = "Running"`.
5. Mark one-time schedules as `automatic_dispatched` and clear `next_run_at`.
6. Return the claimed schedule only after the complete state is persisted.

Create the task only after the claim, or provide an atomic rollback that removes the task if worker dispatch fails. Both the scheduler loop and Run Now must use the same claim path.

**Acceptance criteria:** Concurrent scheduler and Run Now requests produce at most one task. A failed claim leaves no newly-created orphan task. Repeated Run Now requests while a task is active return `409`.

### Issue 7 — Orphaned tasks need an explicit visibility policy

**Problem:** A task can retain `schedule_id` after its schedule is deleted. A simple schedule lookup cannot distinguish an intentionally deleted schedule from a missing or corrupted schedule, and the current plan gives inconsistent fallback behavior.

**Solution:** Enrich scheduled tasks with an explicit schedule state:

```json
{
  "schedule_enabled": null,
  "schedule_exists": false,
  "schedule_state": "orphaned"
}
```

For a valid schedule, return `schedule_exists: true` and `schedule_state: "active"` or `"paused"`. Treat orphaned tasks as visible in Crawls so an active crawl cannot disappear, and label them as orphaned/scheduled history in the UI. Do not silently convert them into manual tasks.

**Acceptance criteria:** Deleting a schedule does not delete its task history or hide an active worker. The API consistently identifies active, paused, and orphaned schedule-linked tasks.

### Issue 8 — New frontend rendering can introduce XSS

**Problem:** The proposed schedule/task templates continue to use `innerHTML` with values such as schedule names, URLs, hostnames, statuses, and error messages. These values can be user-controlled or retrieved from external websites.

**Solution:** Do not interpolate untrusted values directly into HTML. Prefer DOM construction with `textContent` and `setAttribute`. If a template is required, add one shared `escapeHtml()` helper and apply it to every dynamic value before insertion. Keep URLs restricted to validated HTTP(S) values and never create an executable `href` or event attribute from raw task data.

**Acceptance criteria:** Names, URLs, statuses, error messages, and report metadata containing HTML or script characters render as text. Add regression tests for `<script>`, event-handler attributes, and dangerous URL values on both the Schedules and Crawls pages.

### Issue 9 — The plan does not match the current one-time schedule data model

**Problem:** The plan still describes new schedules primarily with `frequency` and `cron_expr`, while the current UI creates one-time schedules using `run_at`, `timezone`, `frequency = "once"`, and `next_run_at`. This can cause the implementation to reintroduce the disabled cron UI or overwrite one-time schedule data.

**Solution:** Make the one-time model the primary contract:

```json
{
  "frequency": "once",
  "run_at": "2026-10-03T12:30:00+00:00",
  "timezone": "Asia/Kolkata",
  "next_run_at": "2026-10-03T12:30:00+00:00"
}
```

Keep cron parsing only as legacy backend compatibility code. Do not expose it in the active form. Parse `datetime-local` values as Asia/Kolkata local time, normalize them to UTC on the server, reject past times, and preserve the timezone for display and editing.

**Acceptance criteria:** A selected local time runs once at the intended instant, survives server restarts, is not rescheduled after completion, and can be edited without timezone drift. Legacy `cron_expr = "0"` data does not break schedule loading.

### Issue 10 — Automated coverage is insufficient for the requested behavior

**Problem:** The existing plan has checklist items but does not require enough backend integration, concurrency, frontend behavior, or lifecycle tests to prove the schedule/task visibility contract.

**Solution:** Add tests before marking the feature complete:

- API tests for `has_active_run`, schedule state, orphaned tasks, and task enrichment.
- Schedule-manager tests for one-time creation, UTC normalization, due claiming, dispatch flags, and no repeat execution.
- Concurrency tests for simultaneous Run Now and scheduler claims.
- Lifecycle tests for pause, resume, cancellation, failure, and cancellation timeout.
- Crawls-page tests for active, paused, manual, and orphaned task visibility.
- Schedule-page tests for Active/Paused tab placement, running badges, counters, and refresh behavior.
- Dashboard tests proving exactly five rows are rendered while statistics use all tasks.
- XSS regression tests for schedule names, URLs, hostnames, statuses, and error messages.

**Acceptance criteria:** The automated suite proves every behavior in the ground-truth tables, including race conditions and failure paths. No feature is considered complete based only on source inspection or a successful manual happy path.

### Issue 11 — Fixed scheduler polling can miss the requested execution time

**Problem:** A fixed 60-second scheduler loop can start a crawl up to almost one minute after the user's selected `run_at` time. This does not satisfy an exact scheduled-time expectation.

**Solution:** Replace fixed polling with a deadline-aware wait:

1. Read the earliest eligible enabled schedule with `next_run_at` in the future.
2. Calculate the delay until that UTC deadline.
3. Sleep until the deadline, while remaining interruptible by server shutdown or schedule changes.
4. Wake immediately when a schedule is created, edited, enabled, or disabled.
5. After waking, atomically claim all schedules whose deadline has arrived.
6. Use a small configurable safety tolerance, defaulting to no more than 2 seconds under normal server load.

The scheduler must still perform a bounded recovery scan after restart so schedules whose deadlines passed while the server was offline are dispatched once according to the documented missed-run policy.

**Acceptance criteria:** A schedule runs at its requested UTC instant within the documented tolerance. Creating or editing an earlier schedule wakes the scheduler immediately. Server shutdown interrupts the wait cleanly, and a missed deadline is not dispatched more than once after restart.

### Issue 12 — Automatic one-time dispatch and manual Run Now must be separated

**Problem:** A retained one-time schedule must not fire repeatedly from scheduler ticks, but a permanent `dispatched` lock would conflict with the core workflow. It could prevent a deliberate Run Now after a cancelled or failed crawl and make pause/resume behavior confusing.

**Solution:** Separate automatic scheduling from explicit manual execution:

- `automatic_dispatched` records whether the scheduled `run_at` occurrence has already been claimed by the automatic scheduler.
- Automatic scheduler claims must reject disabled, `automatic_dispatched`, or already-active schedules.
- Run Now is an explicit manual action and may run a paused schedule without changing `enabled`.
- Run Now must return `409` only when an active task already exists for that schedule.
- After a completed, failed, or cancelled task, a deliberate Run Now may create a new manual task; it must not reset the original scheduled occurrence or make the automatic scheduler fire again.
- Toggling a schedule changes future automatic eligibility only. It must not cancel, restart, or duplicate an existing worker.
- The schedule should expose `automatic_dispatched`, `last_task_id`, and `last_run_status`; active-task status is derived from the linked task record so the UI can distinguish the scheduled occurrence from manual reruns.

**Acceptance criteria:** Automatic execution occurs at most once for a one-time `run_at`. Run Now works for enabled or paused schedules when no task is active. Run Now is rejected only during an active task, and pause/resume/cancel operations never create duplicate tasks.

### Issue 13 — India-only timezone handling must be explicit

**Problem:** The crawler is India-based, so supporting arbitrary global timezones adds unnecessary complexity and can cause inconsistent interpretation of the selected schedule time.

**Solution:**

- Use India Standard Time only, with the canonical timezone identifier `Asia/Kolkata`.
- Treat the user-selected `datetime-local` value as Indian local time.
- Convert it to UTC once on the server and persist both the UTC `run_at` and `timezone = "Asia/Kolkata"`.
- Display the persisted UTC value back in Indian local time when editing or viewing a schedule.
- Never recalculate an already-persisted UTC `run_at` using the server's local timezone.

India does not use daylight-saving transitions, so DST ambiguity and nonexistent-DST-time handling are out of scope.

**Acceptance criteria:** A schedule selected in Indian local time executes at the intended IST time, remains stable after restart, and is unaffected by the server machine's timezone.

### Crawls Page
| Task Type | Filter | Shown On Crawls Page |
|---|---|---|
| Regular crawl | Any status | Always shown |
| Scheduled crawl, schedule is **Active** (enabled=true) | Running/Queued/CancellationRequested | ✅ Shown (with "Scheduled" mode badge) |
| Scheduled crawl, schedule is **Active** (enabled=true) | Completed/Failed/Cancelled | ✅ Shown |
| Scheduled crawl, schedule is **Paused** (enabled=false), task **active or completed** | Any status | ❌ Temporarily hidden while paused |

> **Clarification**: Pausing hides all schedule-linked tasks from the Crawls page without deleting task history or cancelling a worker. Resuming makes those tasks eligible for display again. Manual crawls remain visible.

### Dashboard — Recent Crawls Table
- Show only the **5 most recent tasks** (sorted by `started_at` descending).
- Stats cards (Total Crawls, Pages Crawled, Success Rate, Avg Time) remain calculated from **all tasks**, not just 5.
- The "View All Crawls →" button navigates to `/crawls`.

---

## What Currently Exists (Verified)

### Backend
- `GET /api/tasks` — returns ALL tasks, sorted newest first. **No limit parameter.**
- `GET /api/schedules` — currently returns persisted schedule fields and does not yet include `has_active_run` enrichment.
- Task objects have: `id`, `url`, `status`, `schedule_id`, `target_domain`, `report_domain`, `progress`, `pages_crawled`, `started_at`, `completed_at`, `duration`, `error`, `request_config`.
- **Target schedule contract after Step 0:** New schedule objects have `id`, `name`, `url`, `enabled`, `frequency: "once"`, `run_at`, `timezone`, `config`, `last_run_at`, `last_run_status`, `last_task_id`, `next_run_at`, `automatic_dispatched`, and `created_at`. `cron_expr` is retained only for legacy compatibility and is not exposed by the active form.

### Frontend
- `schedules.html` + `schedules.js`: Pills show All/Active/Paused filtered by `s.enabled`. No active-run awareness in the schedule row.
- `crawls.html`: Shows ALL tasks with no schedule-awareness filtering.
- `app.js` (dashboard): Fetches all tasks, renders **all** of them in the Recent Crawls table with no limit.

### Missing / Broken
1. **Schedules page**: No "Running Now" indicator when a schedule has an active crawl in progress.
2. **Schedules page**: Pills filter only on `s.enabled` — doesn't account for schedules that have an active task.
3. **Crawls page**: Shows all tasks regardless — paused-schedule tasks are not hidden.
4. **Dashboard**: Shows unlimited tasks in recent table instead of capped at 5.
5. **Backend**: No API endpoint that efficiently joins task+schedule state for the frontend.
6. **Backend**: `GET /api/tasks` has no `limit` or `schedule_active` filter parameter.

---

## Implementation Plan — 5 Changes Required

---

## Change 1: Backend — Add Query Parameters to `GET /api/tasks`

**File**: [backend/api/server.py](file:///d:/YT/Crawler/backend/api/server.py)

**Why**: The frontend needs two things the current endpoint doesn't offer:
- A `limit` parameter (for the dashboard's 5-recent cap)
- The ability to know if a task's parent schedule is currently enabled (for the crawls-page filter)

**Current code** (line 389–391):
```python
@app.get("/api/tasks")
def get_all_tasks():
    return task_manager.get_all_tasks()
```

**New code**:
```python
@app.get("/api/tasks")
def get_all_tasks(limit: Optional[int] = Query(default=None, ge=1, le=1000)):
    tasks = task_manager.get_all_tasks()   # already sorted newest-first

    # Enrich each task with its parent schedule's enabled state
    # so the frontend can make filtering decisions without a second request
    schedule_map: dict[str, bool] = {
        s["id"]: s.get("enabled", True)
        for s in schedule_manager.get_all()
    }
    for task in tasks:
        sid = task.get("schedule_id")
        if sid:
            task["schedule_enabled"] = schedule_map.get(sid, None)
            task["schedule_exists"] = sid in schedule_map
            task["schedule_state"] = "active" if schedule_map.get(sid) is True else "paused" if schedule_map.get(sid) is False else "orphaned"
        else:
            task["schedule_enabled"] = None   # manual crawl
            task["schedule_exists"] = False
            task["schedule_state"] = "manual"

    if limit is not None:
        tasks = tasks[:limit]

    return tasks
```

**What this adds to each task object**:
- `schedule_enabled: true` — task belongs to an **active** schedule
- `schedule_enabled: false` — task belongs to a **paused** schedule
- `schedule_enabled: null` — task is manual or orphaned; inspect `schedule_state`
- `schedule_state: active|paused|orphaned|manual` — explicit parent state

**No changes to `task_manager.py`** — enrichment happens at the route level to avoid coupling the manager to schedule data.

---

## Change 2: Backend — Add Active-Run Count to `GET /api/schedules`

**File**: [backend/api/server.py](file:///d:/YT/Crawler/backend/api/server.py)

**Why**: The Schedules page needs to show a "Running Now" badge when a schedule has an active task. Currently `GET /api/schedules` returns schedule data but nothing about whether there is a currently running task for that schedule.

**Current code** (line 543–545):
```python
@app.get("/api/schedules")
def list_schedules():
    return schedule_manager.get_all()
```

**New code**:
```python
@app.get("/api/schedules")
def list_schedules():
    schedules = schedule_manager.get_all()

    # Build a set of schedule IDs that have an actively running task
    active_schedule_ids: set[str] = set()
    for task in task_manager.get_all_tasks():
        sid = task.get("schedule_id")
        if sid and task.get("status") in {"Queued", "Running", "CancellationRequested"}:
            active_schedule_ids.add(sid)

    # Inject has_active_run into each schedule object
    for sched in schedules:
        sched["has_active_run"] = sched["id"] in active_schedule_ids

    return schedules
```

**What this adds to each schedule object**:
- `has_active_run: true` — at least one task with status Queued/Running/CancellationRequested exists for this schedule
- `has_active_run: false` — no active task for this schedule

**No new endpoint needed** — enrichment is inline, cheap (O(tasks + schedules)), and correct.

---

## Change 3: Frontend — Schedules Page (`schedules.js`)

**File**: [frontend/scripts/schedules.js](file:///d:/YT/Crawler/frontend/scripts/schedules.js)

### 3A: Fix Pill Filter Logic

**Current logic** (line 98–102):
```javascript
let filtered = allSchedules.filter(s => {
    if (currentFilter === 'active') return s.enabled;
    if (currentFilter === 'paused') return !s.enabled;
    return true;
});
```

**Problem**: The schedule row must remain in the tab selected by its `enabled` state while independently showing whether a crawl is running.

**Updated filter logic** — use only the schedule toggle for tab placement:

```javascript
let filtered = allSchedules.filter(s => {
    if (currentFilter === 'active') {
        return s.enabled;
    }
    if (currentFilter === 'paused') {
        return !s.enabled;
    }
    return true;  // 'all' shows everything
});
```

**Update count logic** in `updateCounts()`:
```javascript
function updateCounts() {
    countAll.textContent = allSchedules.length;
    // Tab counts follow the schedule toggle; running state is shown separately.
    countActive.textContent = allSchedules.filter(s => s.enabled).length;
    countPaused.textContent = allSchedules.filter(s => !s.enabled).length;
}
```

### 3B: Add "Running Now" Badge to Schedule Row

**Current row render** (inside `renderSchedules()`, the `tr.innerHTML` template):

The status column currently shows only the toggle switch. Add a "Running Now" indicator that appears when `s.has_active_run === true`.

**Replace the status `<td>` in the `tr.innerHTML` template**:

```javascript
// BEFORE (line 121-126):
`<td>
    <label class="toggle-switch">
        <input type="checkbox" ${s.enabled ? 'checked' : ''} class="sched-toggle">
        <span class="toggle-slider"></span>
    </label>
</td>`

// AFTER — add running-now badge beside the toggle:
`<td>
    <div style="display:flex; align-items:center; gap:8px;">
        <label class="toggle-switch">
            <input type="checkbox" ${s.enabled ? 'checked' : ''} class="sched-toggle">
            <span class="toggle-slider"></span>
        </label>
        ${s.has_active_run ? `<span class="running-now-badge">🔄 Running</span>` : ''}
    </div>
</td>`
```

**Add "Running Now" badge styles** to [frontend/styles/styles.css](file:///d:/YT/Crawler/frontend/styles/styles.css) (or inside the `<style>` block in schedules.html):

```css
.running-now-badge {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 2px 8px;
    border-radius: 20px;
    font-size: 11px;
    font-weight: 600;
    background: var(--soft-blue, rgba(59,130,246,0.1));
    color: var(--accent-blue, #3b82f6);
    animation: pulse-badge 2s ease-in-out infinite;
    white-space: nowrap;
}

@keyframes pulse-badge {
    0%, 100% { opacity: 1; }
    50% { opacity: 0.6; }
}
```

### 3C: Show Active-Run Task Link in "Last Run" Column

When `s.has_active_run === true`, the Last Run column should show "In Progress…" with a link to the Crawls page filtered to this schedule.

**Replace the `lastRun` variable and the Last Run cell**:

```javascript
// BEFORE:
const lastRun = s.last_run_at ? new Date(s.last_run_at).toLocaleString() : 'Never';

// AFTER — if running now, show in-progress text:
let lastRunText;
if (s.has_active_run) {
    lastRunText = `<span style="color:var(--accent-blue); font-weight:500;">⏳ In Progress…</span>`;
} else if (s.last_run_at) {
    const formatted = new Date(s.last_run_at).toLocaleString();
    lastRunText = `${formatted} ${statusBadge}`;
} else {
    lastRunText = 'Never';
}
```

**Update the Last Run cell** (line 128) to use `lastRunText`:
```javascript
// BEFORE:
`<td style="font-size:13px;">${lastRun} ${statusBadge}</td>`

// AFTER:
`<td style="font-size:13px;">${lastRunText}</td>`
```

*(Note: `statusBadge` is already embedded in `lastRunText` when not running)*

### 3D: Handle "Run Now" Return Value and Refresh

The current "Run Now" handler refreshes the schedule list after success. Keep that refresh, but first update the backend so one-time schedules are retained instead of deleted. After `POST /api/schedules/{id}/run-now`, the next `GET /api/schedules` must include the same schedule with `has_active_run: true`.

The backend must atomically claim the schedule, persist `last_task_id`, `last_run_status = "Running"`, and `next_run_at = None`, then start the worker. A manual Run Now consumes the pending automatic occurrence so it cannot fire later. A second Run Now call must return `409` while the linked task is active.

**However**, increase the auto-refresh interval so the "Running" state stays live:

```javascript
// BEFORE (line 238):
setInterval(loadSchedules, 15000);

// AFTER — refresh every 5s while any schedule has an active run:
function scheduleRefresh() {
    const hasActive = allSchedules.some(s => s.has_active_run);
    return hasActive ? 5000 : 15000;
}

let _refreshTimer = null;
function armRefresh() {
    if (_refreshTimer) clearTimeout(_refreshTimer);
    _refreshTimer = setTimeout(async () => {
        await loadSchedules();
        armRefresh();
    }, scheduleRefresh());
}
// Replace the setInterval call:
armRefresh();
```

---

## Change 4: Frontend — Crawls Page (`crawls.html`)

**File**: [frontend/pages/crawls.html](file:///d:/YT/Crawler/frontend/pages/crawls.html)

The relevant JS is in the `<script>` block inside crawls.html (confirmed: there is no separate crawls.js file).

### 4A: Filter All Paused-Schedule Tasks

**Find the `fetchAndRender()` function** in the crawls.html script (around line 498+). After fetching tasks, add a filter before rendering:

```javascript
// CURRENT (after fetch):
const tasks = await res.json();
// ... renders all tasks

// NEW — hide every task belonging to a paused schedule:
const visibleTasks = tasks.filter(task => {
    return !task.schedule_id || task.schedule_enabled === true || task.schedule_state === 'orphaned';
});
```

**Pass `visibleTasks` instead of `tasks`** to the render function:
```javascript
// BEFORE:
renderTasks(tasks);   // or however the render call is named

// AFTER:
renderTasks(visibleTasks);
```

### 4B: Update Mode Badge in Crawls Table

Currently the "Mode" column (line 591) shows `<span>crawl</span>` for all tasks. Update it to show the task source:

```javascript
// BEFORE (line 591):
`<td><span style="font-size:12px; color:var(--text-muted);">crawl</span></td>`

// AFTER — show whether it's manual or scheduled:
const modeLabel = task.schedule_id
    ? `<span style="font-size:12px; color:var(--accent-blue); font-weight:500;">scheduled</span>`
    : `<span style="font-size:12px; color:var(--text-muted);">manual</span>`;
// Then use ${modeLabel} in the template
```

---

## Change 5: Frontend — Dashboard (`app.js`)

**File**: [frontend/scripts/app.js](file:///d:/YT/Crawler/frontend/scripts/app.js)

### 5A: Cap Recent Crawls Table at 5

**Current `fetchTasks()` function** (line 99–108):
```javascript
async function fetchTasks() {
    try {
        const res = await fetch('/api/tasks');
        const tasks = await res.json();
        renderTable(tasks);
        updateStats(tasks);
    } catch (error) {
        console.error('Failed to fetch tasks:', error);
    }
}
```

**Updated function — fetch all for stats, but limit table to 5**:
```javascript
async function fetchTasks() {
    try {
        const res = await fetch('/api/tasks');
        const allTasks = await res.json();
        
        // Stats are computed from ALL tasks
        updateStats(allTasks);
        
        // Recent Crawls table shows only the 5 most recent
        const recentTasks = allTasks.slice(0, 5);
        renderTable(recentTasks);
    } catch (error) {
        console.error('Failed to fetch tasks:', error);
    }
}
```

> **Why not use `?limit=5` query param?** Because the stats (`statTotal`, `statPages`, `statSuccess`, `statAvg`) must reflect all tasks. If we used `?limit=5`, the stats would be wrong. We fetch all, slice for rendering, and compute stats from the full array.

### 5B: Update `updateStats()` to Compute Correctly from All Tasks

The current `updateStats()` is already computing from the tasks array passed to it. With the change above, it receives `allTasks` — so the stats remain accurate. **No change needed to `updateStats()`**.

### 5C: Update `renderTable()` to Show Scheduled Badge

The current table has a "Mode" column? Let's check: looking at `index.html` the table headers are: Crawl, Status, Progress, Pages, Started, Duration, Actions — **no Mode column**. Don't add one to keep the dashboard compact.

However, add a small "scheduled" tag in the name cell when `task.schedule_id` exists:

```javascript
// In renderTable(), in the tr.innerHTML template, inside the name cell:
// BEFORE:
`<span class="crawl-title">${hostname}</span>
 <span class="crawl-url">${task.url...}</span>`

// AFTER — add a scheduled badge if applicable:
`<span class="crawl-title">${hostname} ${task.schedule_id ? '<span class="sched-tag">scheduled</span>' : ''}</span>
 <span class="crawl-url">${task.url...}</span>`
```

Add CSS for `.sched-tag` to `styles.css`:
```css
.sched-tag {
    display: inline-block;
    padding: 1px 6px;
    border-radius: 4px;
    font-size: 10px;
    font-weight: 600;
    background: var(--soft-blue, rgba(59,130,246,0.1));
    color: var(--accent-blue, #3b82f6);
    vertical-align: middle;
    margin-left: 4px;
}
```

---

## Full File Change Summary

| File | Change | Lines Affected |
|---|---|---|
| [backend/services/schedule_manager.py](file:///d:/YT/Crawler/backend/services/schedule_manager.py) | Add atomic one-time schedule claim/dispatch state, `run_at`/`automatic_dispatched` persistence, duplicate-run rejection, terminal-state updates, and separate automatic/manual claim rules | Create/update/claim methods |
| [backend/api/server.py](file:///d:/YT/Crawler/backend/api/server.py) | Update the scheduler loop to claim once, retain one-time schedules, set `next_run_at = None`, and never dispatch a completed one-time schedule again | `_schedule_checker_loop()` |
| [backend/api/server.py](file:///d:/YT/Crawler/backend/api/server.py) | Update `Run Now` to use the same atomic claim path, retain the schedule, and return `409` for an already-active run | `run_schedule_now()` |
| [backend/api/server.py](file:///d:/YT/Crawler/backend/api/server.py) | Validate and pass the one-time `run_at` and browser `timezone` fields for schedule create/update; retain cron fields only for legacy records | `ScheduleCreateRequest`, create/update routes |
| [backend/api/server.py](file:///d:/YT/Crawler/backend/api/server.py) | Add `limit` param + `schedule_enabled` enrichment to `GET /api/tasks` | Lines 389–391 → replace |
| [backend/api/server.py](file:///d:/YT/Crawler/backend/api/server.py) | Add `has_active_run` enrichment to `GET /api/schedules` | Lines 543–545 → replace |
| [frontend/scripts/schedules.js](file:///d:/YT/Crawler/frontend/scripts/schedules.js) | Filter tabs/counts by `enabled`; use `has_active_run` only for running badges and status text | Lines 90–94, 98–102 |
| [frontend/scripts/schedules.js](file:///d:/YT/Crawler/frontend/scripts/schedules.js) | Add "Running Now" badge to schedule row status cell | Lines 115–142 |
| [frontend/scripts/schedules.js](file:///d:/YT/Crawler/frontend/scripts/schedules.js) | Update Last Run cell to show "In Progress…" during active run | Lines 111–113, 128 |
| [frontend/scripts/schedules.js](file:///d:/YT/Crawler/frontend/scripts/schedules.js) | Replace `setInterval` with adaptive-rate `armRefresh()` | Line 238 |
| [frontend/pages/crawls.html](file:///d:/YT/Crawler/frontend/pages/crawls.html) | Add `visibleTasks` filter to hide all paused-schedule tasks while preserving manual/orphaned tasks | After fetch, before render |
| [frontend/pages/crawls.html](file:///d:/YT/Crawler/frontend/pages/crawls.html) | Update Mode badge to show "scheduled" vs "manual" | Line 591 |
| [frontend/scripts/app.js](file:///d:/YT/Crawler/frontend/scripts/app.js) | Slice `allTasks` to 5 for table, keep full array for stats | Lines 99–108 |
| [frontend/scripts/app.js](file:///d:/YT/Crawler/frontend/scripts/app.js) | Add "scheduled" tag in name cell for dashboard table | Line 147–185 area |
| [frontend/styles/styles.css](file:///d:/YT/Crawler/frontend/styles/styles.css) (or `<style>` blocks) | Add `.running-now-badge`, `@keyframes pulse-badge`, `.sched-tag` | New CSS rules |
| [frontend/pages/crawls.html](file:///d:/YT/Crawler/frontend/pages/crawls.html), [frontend/scripts/schedules.js](file:///d:/YT/Crawler/frontend/scripts/schedules.js), [frontend/scripts/app.js](file:///d:/YT/Crawler/frontend/scripts/app.js), [frontend/scripts/reports.js](file:///d:/YT/Crawler/frontend/scripts/reports.js) | Replace unsafe dynamic `innerHTML` interpolation with DOM APIs or escaped values; validate dynamic URLs | All dynamic rendering paths |

---

## Edge Cases — Verified and Handled

| Scenario | Behaviour | Handled By |
|---|---|---|
| Schedule is enabled, user clicks "Run Now" | Task appears in Active tab with "Running" badge | Change 2 (`has_active_run`) + Change 3B |
| Schedule is enabled, auto-scheduler fires | Same as above | Same |
| Schedule is paused | All linked tasks disappear from Crawls page but remain stored | Change 4A schedule-state filter |
| Schedule is resumed | Linked tasks become eligible for Crawls-page display again | Change 4A schedule-state filter |
| Schedule is deleted while task runs | Task receives `schedule_state: "orphaned"` and remains visible | Change 1 explicit orphan metadata |
| Task has no `schedule_id` | `schedule_state: "manual"` → always shown on Crawls page | Change 1 explicit task state |
| Dashboard loads with 200 historical tasks | Table shows 5, stats reflect 200 | Change 5A |
| Schedule has `has_active_run: true` but is paused (enabled=false) | Appears in **Paused** tab with a running badge | Change 3A toggle-based filter |
| User clicks Run Now for a paused schedule | Schedule remains in Paused, shows a running badge, and creates one task without enabling future automatic runs | Issue 3 retained schedule + explicit manual dispatch |
| Schedule transitions from running to done | Next auto-refresh (≤5s) clears the "Running" badge | Change 3D adaptive refresh |
| Concurrent scheduler and Run Now requests for the same schedule | Exactly one task is created; the losing request returns `409` and creates no orphan task | Issue 6 atomic claim + Change 2 `has_active_run` |

---

## Detailed Execution Steps (In Order)

### Step 0 — Establish the One-Time Schedule Contract

Before changing the frontend or scheduler routes, update the schedule request and persistence contract:

- Accept `run_at` and `timezone` on create and update requests.
- Treat `frequency = "once"` as the active schedule type.
- Normalize naive `datetime-local` values from Asia/Kolkata local time to UTC.
- Reject missing, malformed, or past `run_at` values.
- Persist `run_at`, `timezone`, `next_run_at`, and `automatic_dispatched`.
- Keep `cron_expr` parsing only for legacy records; do not render or require it in the active UI.
- Preserve one-time schedule rows after dispatch and after worker completion.

### Required deletion-path correction

Remove both automatic schedule deletions from `backend/api/server.py`:

1. The `schedule_manager.delete(sched["id"])` call in `_schedule_checker_loop()` after `claim_due_schedule()` succeeds.
2. The `schedule_manager.delete(sched_id)` call in `run_schedule_now()` after `claim_schedule()` succeeds.

Neither execution path may delete a schedule. They must update its dispatch fields and retain the row for Active/Paused visibility and final status reporting. `schedule_manager.delete()` remains valid only for the explicit `DELETE /api/schedules/{sched_id}` user action.

The API and storage tests must verify this contract before the visibility changes are implemented.

### Step 1 — Backend: Enrich `GET /api/tasks`

Open [backend/api/server.py](file:///d:/YT/Crawler/backend/api/server.py), find the route at line 389:

```python
@app.get("/api/tasks")
def get_all_tasks():
    return task_manager.get_all_tasks()
```

Replace with:

```python
@app.get("/api/tasks")
def get_all_tasks(limit: Optional[int] = Query(default=None, ge=1, le=1000)):
    tasks = task_manager.get_all_tasks()

    # Build schedule-id → enabled lookup (one fetch, O(schedules))
    schedule_map: dict[str, bool] = {
        s["id"]: bool(s.get("enabled", True))
        for s in schedule_manager.get_all()
    }

    # Enrich each task with its parent schedule's enabled state
    for task in tasks:
        sid = task.get("schedule_id")
        if sid and sid in schedule_map:
            task["schedule_enabled"] = schedule_map[sid]
            task["schedule_exists"] = True
            task["schedule_state"] = "active" if schedule_map[sid] else "paused"
        elif sid:
            task["schedule_enabled"] = None
            task["schedule_exists"] = False
            task["schedule_state"] = "orphaned"
        else:
            task["schedule_enabled"] = None
            task["schedule_exists"] = False
            task["schedule_state"] = "manual"

    if limit is not None:
        tasks = tasks[:limit]

    return tasks
```

No imports needed — `schedule_manager` is already imported at the top of `server.py`.

---

### Step 2 — Backend: Enrich `GET /api/schedules`

In the same file, find line 543:

```python
@app.get("/api/schedules")
def list_schedules():
    return schedule_manager.get_all()
```

Replace with:

```python
@app.get("/api/schedules")
def list_schedules():
    schedules = schedule_manager.get_all()

    # Find which schedule IDs have an actively running task
    active_sids: set[str] = set()
    for task in task_manager.get_all_tasks():
        sid = task.get("schedule_id")
        if sid and task.get("status") in {"Queued", "Running", "CancellationRequested"}:
            active_sids.add(sid)

    for sched in schedules:
        sched["has_active_run"] = sched["id"] in active_sids

    return schedules
```

---

### Step 3 — Frontend: `schedules.js` — Full Rewrite of Key Functions

Open [frontend/scripts/schedules.js](file:///d:/YT/Crawler/frontend/scripts/schedules.js).

**3A: Replace `updateCounts()` function** (lines 90–94):
```javascript
// BEFORE:
function updateCounts() {
    countAll.textContent = allSchedules.length;
    countActive.textContent = allSchedules.filter(s => s.enabled).length;
    countPaused.textContent = allSchedules.filter(s => !s.enabled).length;
}

// AFTER:
function updateCounts() {
    countAll.textContent = allSchedules.length;
    countActive.textContent = allSchedules.filter(s => s.enabled).length;
    countPaused.textContent = allSchedules.filter(s => !s.enabled).length;
}
```

**3B: Replace the filter block in `renderSchedules()`** (lines 98–102):
```javascript
// BEFORE:
let filtered = allSchedules.filter(s => {
    if (currentFilter === 'active') return s.enabled;
    if (currentFilter === 'paused') return !s.enabled;
    return true;
});

// AFTER:
let filtered = allSchedules.filter(s => {
    if (currentFilter === 'active') return s.enabled;
    if (currentFilter === 'paused') return !s.enabled;
    return true;
});
```

**3C: Replace the Last Run variable block** (lines 111–113):
```javascript
// BEFORE:
const nextRun = s.enabled ? (s.next_run_at ? new Date(s.next_run_at).toLocaleString() : 'Pending') : 'Paused';
const lastRun = s.last_run_at ? new Date(s.last_run_at).toLocaleString() : 'Never';
const statusBadge = s.last_run_status ? `<span style="...">` : '';

// AFTER:
const nextRun = s.enabled ? (s.next_run_at ? new Date(s.next_run_at).toLocaleString() : 'Pending') : 'Paused';
const statusBadge = s.last_run_status && !s.has_active_run
    ? `<span style="font-size:11px; padding:2px 6px; border-radius:4px; margin-left:6px; background:${s.last_run_status === 'Completed' ? 'var(--soft-green)' : s.last_run_status === 'Running' ? 'var(--soft-blue)' : 'var(--soft-orange)'}; color:${s.last_run_status === 'Completed' ? 'var(--accent-green)' : s.last_run_status === 'Running' ? 'var(--accent-blue)' : 'var(--accent-orange)'};">${s.last_run_status}</span>`
    : '';

let lastRunCell;
if (s.has_active_run) {
    lastRunCell = `<span style="color:var(--accent-blue); font-weight:500; font-size:13px;">⏳ In Progress…</span>`;
} else if (s.last_run_at) {
    lastRunCell = `${new Date(s.last_run_at).toLocaleString()} ${statusBadge}`;
} else {
    lastRunCell = 'Never';
}
```

**3D: Replace the status `<td>` in `tr.innerHTML`** (the toggle column, currently lines 122–126):
```javascript
// BEFORE:
`<td>
    <label class="toggle-switch">
        <input type="checkbox" ${s.enabled ? 'checked' : ''} class="sched-toggle">
        <span class="toggle-slider"></span>
    </label>
</td>`

// AFTER:
`<td>
    <div style="display:flex; align-items:center; gap:8px; flex-wrap:wrap;">
        <label class="toggle-switch">
            <input type="checkbox" ${s.enabled ? 'checked' : ''} class="sched-toggle">
            <span class="toggle-slider"></span>
        </label>
        ${s.has_active_run ? `<span class="running-now-badge">🔄 Running</span>` : ''}
    </div>
</td>`
```

**3E: Replace the Last Run `<td>`** (line 128):
```javascript
// BEFORE:
`<td style="font-size:13px;">${lastRun} ${statusBadge}</td>`

// AFTER:
`<td style="font-size:13px;">${lastRunCell}</td>`
```

**3F: Replace the `setInterval` at bottom** (line 238):
```javascript
// BEFORE:
loadSchedules();
setInterval(loadSchedules, 15000);

// AFTER — adaptive refresh rate:
loadSchedules();

let _refreshTimer = null;
function armRefresh() {
    if (_refreshTimer) clearTimeout(_refreshTimer);
    const delay = allSchedules.some(s => s.has_active_run) ? 5000 : 15000;
    _refreshTimer = setTimeout(async () => {
        await loadSchedules();
        armRefresh();
    }, delay);
}
armRefresh();
```

**3G: Add CSS for `.running-now-badge`** — add to the `<style>` block inside [schedules.html](file:///d:/YT/Crawler/frontend/pages/schedules.html) (before `</style>`, around line 90):
```css
.running-now-badge {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 2px 8px;
    border-radius: 20px;
    font-size: 11px;
    font-weight: 600;
    background: rgba(59, 130, 246, 0.12);
    color: #3b82f6;
    animation: pulse-badge 2s ease-in-out infinite;
    white-space: nowrap;
}
@keyframes pulse-badge {
    0%, 100% { opacity: 1; }
    50% { opacity: 0.55; }
}
[data-theme="dark"] .running-now-badge {
    background: rgba(96, 165, 250, 0.15);
    color: #60a5fa;
}
```

---

### Step 4 — Frontend: `crawls.html` — Filter All Paused-Schedule Tasks

Open [frontend/pages/crawls.html](file:///d:/YT/Crawler/frontend/pages/crawls.html).

Find the `fetchAndRender()` function in the `<script>` block. Locate the section where tasks are fetched and passed to the render function.

**Add the filter immediately after the fetch, before render**:

```javascript
// Existing fetch:
const res = await fetch('/api/tasks');
if (!res.ok) throw new Error('fetch failed');
const allTasks = await res.json();

// Hide all tasks belonging to a paused schedule. Manual and orphaned tasks
// remain visible so history and active workers are never lost from the UI.
const tasks = allTasks.filter(task =>
    !task.schedule_id || task.schedule_enabled === true || task.schedule_state === 'orphaned'
);

// Then use `tasks` (filtered) everywhere below — this replaces the former `tasks` variable
```

**Update the Mode column `<td>`** (find line with `crawl` text label, around line 591):
```javascript
// BEFORE:
`<td><span style="font-size:12px; color:var(--text-muted);">crawl</span></td>`

// AFTER:
`<td>${task.schedule_id
    ? `<span style="font-size:12px; color:var(--accent-blue, #3b82f6); font-weight:500;">scheduled</span>`
    : `<span style="font-size:12px; color:var(--text-muted);">manual</span>`
}</td>`
```

---

### Step 5 — Frontend: `app.js` — Dashboard 5-Recent Cap

Open [frontend/scripts/app.js](file:///d:/YT/Crawler/frontend/scripts/app.js).

**Replace the `fetchTasks()` function** (lines 99–108):

```javascript
// BEFORE:
async function fetchTasks() {
    try {
        const res = await fetch('/api/tasks');
        const tasks = await res.json();
        renderTable(tasks);
        updateStats(tasks);
    } catch (error) {
        console.error('Failed to fetch tasks:', error);
    }
}

// AFTER:
async function fetchTasks() {
    try {
        const res = await fetch('/api/tasks');
        const allTasks = await res.json();

        // Stats are computed from ALL tasks (accurate totals)
        updateStats(allTasks);

        // Recent Crawls table shows only the 5 most recent tasks
        // allTasks is already sorted newest-first by the backend
        renderTable(allTasks.slice(0, 5));
    } catch (error) {
        console.error('Failed to fetch tasks:', error);
    }
}
```

**Add `.sched-tag` CSS** — to the `<style>` block in `index.html` or `styles.css`:
```css
.sched-tag {
    display: inline-block;
    padding: 1px 5px;
    border-radius: 3px;
    font-size: 10px;
    font-weight: 600;
    background: rgba(59, 130, 246, 0.1);
    color: #3b82f6;
    vertical-align: middle;
    margin-left: 4px;
    line-height: 1.4;
}
[data-theme="dark"] .sched-tag {
    background: rgba(96, 165, 250, 0.15);
    color: #60a5fa;
}
```

**Update `renderTable()` name cell** (inside `tr.innerHTML`, the `crawl-title` span area):
```javascript
// BEFORE (line 152):
`<span class="crawl-title">${hostname}</span>`

// AFTER — append a "scheduled" tag when applicable:
`<span class="crawl-title">
    ${hostname}
    ${task.schedule_id ? '<span class="sched-tag">scheduled</span>' : ''}
</span>`
```

---

## Cross-Cutting Security Change — Safe Frontend Rendering

This security change is required alongside Changes 3–5. It is not optional or limited to the new schedule badge.

### Rendering rules

1. Keep static HTML templates only for fixed markup.
2. Insert task and schedule values with `textContent` and DOM properties whenever practical.
3. If a template must remain, define one local `escapeHtml()` helper and escape every dynamic string before interpolation.
4. Set links with `element.href` only after validating the URL scheme; never interpolate a raw URL into an HTML attribute.
5. Never interpolate task status, schedule names, URLs, hostnames, errors, report metadata, or external page content into event-handler attributes or executable script.

### Files requiring review

- `frontend/pages/crawls.html` — inline task rows, error messages, and task details.
- `frontend/scripts/schedules.js` — schedule names, URLs, statuses, and running badges.
- `frontend/scripts/app.js` — dashboard hostname, URL, status, and scheduled tag.
- `frontend/scripts/reports.js` — report domains, page titles, contacts, metadata, and download labels.

### Required security tests

Render values containing `<script>alert(1)</script>`, `"><img src=x onerror=alert(1)>`, and `javascript:` URLs. Verify they appear as text or are rejected and never execute. These tests must cover both API-provided values and user-entered schedule names/URLs.

---

## Final Acceptance Checklist

- [ ] `GET /api/schedules` response includes `has_active_run: true/false` for every schedule
- [ ] `GET /api/tasks` response includes `schedule_enabled`, `schedule_exists`, and `schedule_state`
- [ ] Schedules page — Active tab contains only schedules with `enabled=true`
- [ ] Schedules page — Paused tab contains only schedules with `enabled=false`
- [ ] Schedules page — Active count equals enabled schedules; Paused count equals disabled schedules
- [ ] Schedules page — "🔄 Running" badge appears in status column when a crawl is live
- [ ] Schedules page — Last Run cell shows "⏳ In Progress…" during active run
- [ ] Schedules page — "Run Now" click causes schedule to immediately show "Running" badge on next refresh (≤5s)
- [ ] Paused schedule — "Run Now" keeps the schedule in Paused, shows the running badge, and does not set `enabled=true`
- [ ] Crawls page — All tasks from paused schedules are hidden
- [ ] Crawls page — Manual and orphaned tasks remain visible
- [ ] Crawls page — Manual crawls always appear
- [ ] Crawls page — Mode column shows "scheduled" or "manual" correctly
- [ ] Dashboard — Recent Crawls table shows at most 5 rows
- [ ] Dashboard — Total Crawls stat card reflects ALL tasks (not just 5)
- [ ] Dashboard — Pages Crawled, Success Rate, Avg Time stats reflect ALL tasks
- [ ] Dashboard — "Scheduled" tag appears in name cell for schedule-linked tasks
- [ ] One-time schedules retain their row after Run Now and automatic dispatch
- [ ] Automatic scheduler and Run Now paths contain no schedule deletion call
- [ ] Explicit `DELETE /api/schedules/{sched_id}` remains the only schedule deletion path
- [ ] One-time schedules have `next_run_at = null` and cannot dispatch twice
- [ ] Concurrent scheduler and Run Now claims create exactly one task; the losing request returns `409`
- [ ] A rejected concurrent claim creates no orphan task record
- [ ] Pausing hides linked tasks from Crawls without cancelling the worker
- [ ] Resuming reveals linked tasks without creating a duplicate task
- [ ] Orphaned schedule tasks are explicitly identified and remain visible
- [ ] Dynamic frontend values are rendered safely without XSS
- [ ] Concurrency, lifecycle, timezone, visibility, and five-row dashboard tests pass
- [ ] Scheduler timing tests prove execution stays within the documented tolerance
- [ ] Scheduler waits are interruptible and wake when an earlier schedule is created or edited
- [ ] Restart recovery dispatches a missed one-time schedule at most once
- [ ] Automatic one-time dispatch cannot repeat through refresh, restart, or a later scheduler tick
- [ ] Run Now is allowed after a prior task is completed, failed, or cancelled when no task is active
- [ ] Run Now is allowed for paused schedules without setting `enabled=true`
- [ ] Run Now returns `409` only when an active task already exists
- [ ] Schedule timezone is restricted to `Asia/Kolkata`
- [ ] Indian local time is converted to UTC exactly once
- [ ] Persisted UTC `run_at` values do not change when the server timezone changes
