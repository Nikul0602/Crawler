# CrawlMaster — Final Corrected Plan v3 (100% Implementation-Ready)
## Source of Truth: feature_plan.md = behavioral spec, this doc = execution checklist

This v3 fixes all 9 remaining issues from your AI review. No alternatives, no nonexistent methods, no blocking calls.

---

## Fix 1 — Crawls Visibility: Single Rule, No Alternative

**Remove optional UX variant.** Agreed requirement is strict hide.

Final rule (only rule allowed):

```javascript
// frontend/pages/crawls.html
const isManual = !task.schedule_id;
const isOrphaned = task.schedule_state === 'orphaned';
const scheduleEnabled = task.schedule_enabled === true;
const isVisible = isManual || isOrphaned || scheduleEnabled;
```

- Paused schedule tasks = hidden from Crawls, even if Running/Queued
- Worker continues in background (presentation rule, not cancellation)
- Manual tasks always visible
- Orphaned tasks (schedule deleted while running) always visible
- Task history remains in storage, reappears when schedule resumed

Do NOT add `|| isActive`. That was my bad UX suggestion that conflicts with spec. If you want it later, make it a separate feature with explicit product decision.

---

## Fix 2 — Atomic Claim: Use Real Method Names + Task ID Support

**Current reality (verified):**
- ScheduleManager has `_load()` and `_save()`, NOT `_load_from_disk()/_save_to_disk()`
- TaskManager.create_task() generates its own ID, does NOT accept `task_id=` param

**Required changes before claim works:**

### 2A: Update TaskManager to accept explicit ID

```python
# backend/services/task_manager.py
def create_task(self, url: str, schedule_id: str = None, task_id: str = None, ...):
    with self._lock:
        tasks = self._load()
        tid = task_id or str(uuid.uuid4())  # allow explicit ID, else generate
        if tid in tasks:
            raise ValueError("Task ID already exists")
        task = {
            "id": tid,
            "url": url,
            "schedule_id": schedule_id,
            "status": "Queued",
            "started_at": datetime.now(timezone.utc).isoformat(),
            ...
        }
        tasks[tid] = task
        self._save(tasks)
        return task
```

If you cannot change TaskManager, alternative reservation flow:

```python
# Reserve ID first, but create task BEFORE final schedule claim
task = task_manager.create_task(url=sched["url"], schedule_id=sched_id) # generates ID
try:
    schedule_manager.atomic_claim_with_task(sched_id, task["id"], is_manual)
except:
    task_manager.delete_task(task["id"]) # rollback task if claim fails
    raise
```

### 2B: Correct atomic claim using real methods

```python
# backend/services/schedule_manager.py
import threading
from fastapi import HTTPException

class ScheduleManager:
    def __init__(self):
        self._lock = threading.RLock()
    
    def _load(self): # real existing method
        # ... loads from schedules.json
        pass
    
    def _save(self, data): # real existing method
        # ... saves to schedules.json
        pass

    def atomic_claim_with_task(self, schedule_id: str, task_id: str, is_manual: bool = False):
        """
        Coordinated claim that covers schedule + task check.
        Uses single lock covering both managers via global lock in server.py
        """
        with self._lock:
            all_sched = self._load()
            sched = all_sched.get(schedule_id)
            if not sched:
                raise HTTPException(404, "Schedule not found")
            
            # Check enabled (allow manual Run Now on paused)
            if not is_manual and not sched.get("enabled", True):
                raise HTTPException(409, "Schedule paused")
            
            # Check automatic_dispatched for auto only
            if not is_manual and sched.get("automatic_dispatched"):
                raise HTTPException(409, "One-time already dispatched")
            
            # Active task check - read tasks INSIDE same lock context via task_manager
            # Note: task_manager must share same global lock (see Fix 4)
            from .task_manager import task_manager
            active = [t for t in task_manager.get_all_tasks() 
                     if t.get("schedule_id") == schedule_id 
                     and t.get("status") in ("Queued","Running","CancellationRequested")]
            if active:
                raise HTTPException(409, "Active run exists")
            
            # Reserve - persist BEFORE worker
            now = datetime.now(timezone.utc).isoformat()
            sched["last_task_id"] = task_id
            sched["last_run_at"] = now
            sched["last_run_status"] = "Running"
            if sched.get("frequency") == "once":
                # Consumes pending auto occurrence, see Fix 7 semantics
                sched["automatic_dispatched"] = True
                sched["next_run_at"] = None
            
            self._save(all_sched)
            return sched

    def rollback_claim(self, schedule_id: str, previous_state: dict):
        """Rollback if task creation fails after claim"""
        with self._lock:
            all_sched = self._load()
            if schedule_id in all_sched:
                all_sched[schedule_id].update(previous_state)
                self._save(all_sched)
```

---

## Fix 3 — Claim-Before-Task Can Leave Stuck Schedule (Recovery)

**Problem:** Claim first, then create task. If task creation crashes, schedule stays `Running` with no task.

**Solution: Claim with rollback + startup reconciliation**

```python
# server.py - run_schedule_now()
previous = None
task = None
try:
    # Save previous state for rollback
    previous = dict(schedule_manager.get_by_id(sched_id))
    
    # Generate task ID upfront
    task_id = str(uuid.uuid4())
    
    # 1. Claim schedule first (persists Running)
    schedule_manager.atomic_claim_with_task(sched_id, task_id, is_manual=True)
    
    # 2. Create task with same ID
    task = task_manager.create_task(
        url=sched["url"], 
        schedule_id=sched_id, 
        task_id=task_id,
        config=sched.get("config")
    )
    
    # 3. Start worker only after both persisted
    start_worker(task)
    
except Exception as e:
    # Rollback if task creation failed
    if previous and not task:
        schedule_manager.rollback_claim(sched_id, {
            "last_task_id": previous.get("last_task_id"),
            "last_run_at": previous.get("last_run_at"),
            "last_run_status": previous.get("last_run_status"),
            "next_run_at": previous.get("next_run_at"),
            "automatic_dispatched": previous.get("automatic_dispatched", False)
        })
    raise

# Startup reconciliation - in server startup
def reconcile_stuck_schedules():
    schedules = schedule_manager.get_all()
    tasks = {t["id"]: t for t in task_manager.get_all_tasks()}
    for sid, sched in schedules.items():
        if sched.get("last_run_status") == "Running":
            last_tid = sched.get("last_task_id")
            if not last_tid or last_tid not in tasks:
                # Claim exists but no task - was crash between claim and task creation
                schedule_manager.update_fields(sid, {
                    "last_run_status": "Failed",
                    "next_run_at": None if sched.get("frequency")=="once" else sched.get("next_run_at")
                })
            elif tasks[last_tid].get("status") in ("Completed","Failed","Cancelled"):
                # Task finished but schedule not updated (crash after worker)
                schedule_manager.update_fields(sid, {
                    "last_run_status": tasks[last_tid]["status"]
                })
```

Acceptance: No schedule remains `Running` without linked task after restart.

---

## Fix 4 — Lock Not Truly Shared (Coordinated Claim)

**Problem:** Locking only ScheduleManager doesn't protect TaskManager which has separate lock and file.

**Solution:** Single global coordinated lock in server.py covering both

```python
# backend/api/server.py
import threading
# Global lock covering schedule claim + task creation
_claim_lock = threading.RLock()

# In both endpoints and scheduler loop:
def dispatch_schedule(schedule_id: str, is_manual: bool):
    with _claim_lock:  # ONE lock for both managers
        # All checks and mutations happen inside this lock
        # Use schedule_manager._load() and task_manager._load() inside lock
        # Or call methods that don't acquire their own inner lock separately
        # Best: make inner methods _load_no_lock() for use inside global lock
        pass
```

Implementation option: Change ScheduleManager and TaskManager to accept external lock or use same global lock instance.

```python
# services/__init__.py
global_claim_lock = threading.RLock()
schedule_manager = ScheduleManager(lock=global_claim_lock)
task_manager = TaskManager(lock=global_claim_lock)
```

Now atomic claim truly atomic across both files.

---

## Fix 5 — Deadline-Aware Wait Blocking FastAPI (Async Fix)

**Problem:** `threading.Event.wait()` blocks async event loop, freezes API.

**Solution:** Use `asyncio.Event` with thread-safe notification

```python
# backend/api/server.py
import asyncio
import threading
from datetime import datetime, timezone

class Scheduler:
    def __init__(self):
        self._wake_event = asyncio.Event()  # async event
        self._shutdown = False
        self._thread_wake = threading.Event()  # for thread -> async notification
    
    async def _checker_loop(self):
        while not self._shutdown:
            schedules = schedule_manager.get_all()
            enabled = [s for s in schedules if s.get("enabled") and s.get("next_run_at") and not s.get("automatic_dispatched")]
            
            if not enabled:
                try:
                    await asyncio.wait_for(self._wake_event.wait(), timeout=60)
                except asyncio.TimeoutError:
                    pass
                self._wake_event.clear()
                continue
            
            earliest = min(enabled, key=lambda s: s["next_run_at"])
            due_utc = datetime.fromisoformat(earliest["next_run_at"].replace("Z","+00:00"))
            now_utc = datetime.now(timezone.utc)
            delay = (due_utc - now_utc).total_seconds()
            
            if delay <= 0:
                # Due - dispatch inside global claim lock (run in thread pool to avoid blocking)
                await asyncio.to_thread(self._dispatch_due_schedules)
            else:
                try:
                    await asyncio.wait_for(self._wake_event.wait(), timeout=delay)
                except asyncio.TimeoutError:
                    # Timeout = due time reached
                    await asyncio.to_thread(self._dispatch_due_schedules)
                self._wake_event.clear()

    def notify_change(self):
        """Called from synchronous API handlers (create/edit/toggle) - thread-safe"""
        # Set async event from sync context
        try:
            loop = asyncio.get_running_loop()
            loop.call_soon_threadsafe(self._wake_event.set)
        except RuntimeError:
            # No loop running yet
            self._wake_event.set()

scheduler = Scheduler()

# In API handlers:
@app.post("/api/schedules")
def create_schedule(...):
    # ... create ...
    scheduler.notify_change()
    return schedule
```

This never blocks FastAPI. `wait_for` with timeout = deadline, woken immediately on change.

---

## Fix 6 — India-Only API Fields Alignment

**Current API uses `run_at` (UTC string). Better-Plan introduced `run_at_local` - inconsistent.**

**Final consistent contract (align with feature_plan.md):**

Pydantic model:
```python
from typing import Literal
from pydantic import BaseModel

class ScheduleCreateRequest(BaseModel):
    name: str
    url: str
    run_at_local: str  # e.g. "2026-10-03T18:00" - IST local datetime-local, NO timezone suffix
    timezone: Literal["Asia/Kolkata"] = "Asia/Kolkata"  # locked, reject others
    config: dict = {}

class ScheduleUpdateRequest(BaseModel):
    name: str | None = None
    run_at_local: str | None = None
    timezone: Literal["Asia/Kolkata"] | None = None
    enabled: bool | None = None
```

Frontend payload:
```javascript
// schedules.html
const payload = {
  name: nameInput.value,
  url: urlInput.value,
  run_at_local: datetimeLocalInput.value, // "2026-10-03T18:00"
  timezone: "Asia/Kolkata",
  config: {...}
};
```

Backend conversion (exactly once):
```python
from zoneinfo import ZoneInfo
IST = ZoneInfo("Asia/Kolkata")

def ist_local_to_utc(local_str: str) -> str:
    # local_str = "2026-10-03T18:00"
    naive = datetime.fromisoformat(local_str)
    ist_aware = naive.replace(tzinfo=IST)
    utc = ist_aware.astimezone(timezone.utc)
    if utc <= datetime.now(timezone.utc):
        raise HTTPException(400, "Run time must be future IST time")
    return utc.isoformat()

# In create handler:
utc_run_at = ist_local_to_utc(req.run_at_local)
schedule = {
  "id": uuid,
  "name": req.name,
  "url": req.url,
  "frequency": "once",
  "run_at": utc_run_at,  # UTC persisted
  "next_run_at": utc_run_at,
  "timezone": "Asia/Kolkata",
  "automatic_dispatched": False,
  ...
}
```

Migration for existing records with old `run_at` or `cron_expr="0"`:
- If record has `run_at` already UTC, keep it
- If has `cron_expr`, treat as legacy, set `frequency="once"`, `run_at` = existing `next_run_at` or now+1h
- Ensure all new records have `timezone="Asia/Kolkata"` and reject others in API validation

---

## Fix 7 — automatic_dispatched Semantics (Clear Definition)

**Document explicitly:**

```json
"automatic_dispatched": true means "the pending automatic one-time occurrence has been consumed"
```

Rules:

1. Automatic dispatch (scheduler fires at next_run_at):
   - Sets `automatic_dispatched=true`, `next_run_at=None`, `last_run_status=Running`
   - Schedule remains visible, never auto-dispatches again

2. Run Now BEFORE scheduled time:
   - Also consumes pending auto occurrence
   - Sets `automatic_dispatched=true`, `next_run_at=None`
   - Reason: user explicitly ran it early, don't run again automatically
   - Allowed even when schedule is paused (does NOT set enabled=true)

3. Later manual Run Now AFTER completion:
   - Allowed when no active task exists
   - `automatic_dispatched` stays true (doesn't prevent manual reruns)
   - Check is only: active task exists? If no, allow manual Run Now
   - Completed/Failed/Cancelled tasks do NOT permanently block manual Run Now

4. Resume (enabled toggle) does NOT reset `automatic_dispatched` for once schedules
   - One-time schedule dispatched once = done. User must create new schedule or use explicit rerun action.

Implementation: `automatic_dispatched` checked only for automatic claims (`is_manual=False`). Manual claims ignore it (except for active task check).

---

## Fix 8 — XSS Coverage (Complete Audit)

Better-Plan identified files but needs enforcement.

**Required audit of every `innerHTML`:**

- `frontend/pages/crawls.html` - task.url, task.error, hostname, target_domain
- `frontend/scripts/app.js` - hostname, url, status, duration
- `frontend/scripts/schedules.js` - schedule name, url, last_run_status, has_active_run badge
- `frontend/scripts/reports.js` - report domain, page titles, contacts, metadata, download labels

**Enforcement:**

```javascript
// shared helper - put in utils.js and import everywhere
function escapeHtml(s){ return String(s??'').replace(/[&<>"']/g, c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }
function safeUrl(url){
  try { const u=new URL(url); return (u.protocol==='http:'||u.protocol==='https:') ? u.href : '#'; }
  catch { return '#'; }
}

// WRONG:
row.innerHTML = `<td>${task.url}</td>`;

// RIGHT:
const td = document.createElement('td');
td.textContent = task.url; // auto-escapes
// or
td.innerHTML = `<a href="${escapeHtml(safeUrl(task.url))}">${escapeHtml(task.hostname)}</a>`;
// Never:
element.setAttribute('onclick', `run('${task.id}')`); // XSS via id
// Use:
button.addEventListener('click', () => run(task.id));
```

**Regression tests (must pass):**
- Schedule name = `<img src=x onerror=alert(1)>` renders as text, no alert
- URL = `javascript:alert(1)` renders as `#` link
- Error = `"><svg onload=alert(1)>` renders as text
- Report title = `<script>alert(1)</script>` renders as text

---

## Fix 9 — Automated Tests (Not Manual Only)

Final behavior requires automated tests, not manual checklist.

**Backend pytest (7 tests):**

```python
def test_has_active_run():
    # Create schedule + Running task, GET /api/schedules returns has_active_run=True

def test_paused_hides_from_crawls():
    # Create paused schedule + task, GET /api/tasks returns task with enabled=False
    # Frontend filter hides it

def test_run_now_retains_schedule():
    # POST /run-now, assert schedule still exists, next_run_at=None, automatic_dispatched=True

def test_duplicate_run_now_409():
    # Two concurrent POST /run-now, one 200 one 409, only 1 task created

def test_scheduler_run_now_race():
    # Thread 1: scheduler loop claiming, Thread 2: Run Now same schedule
    # Assert exactly 1 task, 1 success 1x409, no orphan

def test_restart_recovery():
    # Simulate crash: schedule last_run_status=Running but no task file
    # Call reconcile_stuck_schedules(), assert status=Failed

def test_ist_to_utc():
    # POST with run_at_local="2026-10-03T18:00", timezone="Asia/Kolkata"
    # Assert stored run_at = "2026-10-03T12:30:00+00:00"
```

**Frontend tests (use Vitest or manual automated):**

- Dashboard renders exactly 5 rows when 10 tasks exist, stats show 10
- Schedules pill counts = enabled vs disabled
- XSS payloads render as text (query DOM, assert no script element)

---

## Final File Change Summary (Corrected)

| File | Real Methods | Change |
|---|---|---|
| schedule_manager.py | _load(), _save() | Add global lock param, atomic_claim_with_task(), rollback_claim(), update_fields(), reconcile |
| task_manager.py | _load(), _save(), create_task() | Modify create_task to accept task_id param, add delete_task for rollback |
| server.py | _schedule_checker_loop is async | Replace threading.Event with asyncio.Event, add _claim_lock = threading.RLock() covering both managers, add notify_change() calls |
| server.py | ScheduleCreateRequest uses run_at | Change to run_at_local + timezone Literal, add ist_local_to_utc() |
| schedules.js | filter uses enabled | Fix to enabled only, add has_active_run badge, use escapeHtml + safeUrl |
| crawls.html | shows all | Add strict filter isManual||orphaned||enabled, use textContent |
| app.js | renders all | Slice to 5, keep stats from all, escapeHtml |
| reports.js | innerHTML | Audit all dynamic values |

---

## Final Acceptance (100%)

- [ ] Uses only _load()/_save() - no _load_from_disk
- [ ] create_task accepts task_id
- [ ] atomic_claim persists BEFORE worker, rollback on failure
- [ ] Global _claim_lock covers schedule + task
- [ ] Scheduler uses asyncio.Event + wait_for, not threading.Event.wait() blocking
- [ ] notify_change() called on create/edit/toggle/delete, wakes scheduler immediately
- [ ] API uses run_at_local + timezone="Asia/Kolkata" consistently, rejects others
- [ ] run_at stored as UTC, converted exactly once from IST
- [ ] automatic_dispatched semantics documented: consumes auto occurrence, doesn't block manual rerun
- [ ] Crawls filter = strict hide rule only, no alternative
- [ ] All innerHTML audited, safeUrl used, no on* attributes
- [ ] 7 backend pytest + 3 frontend tests pass
- [ ] No schedule deletion in Run Now or scheduler - only DELETE endpoint

This v3 is now fully aligned with feature_plan.md as source of truth and implementation-ready.
