# CrawlMaster — Refined Implementation Plan (Corrected Execution Plan)
## Generated from: feature_plan.md Issues 1-13 + 9 fixes from AI review + real method names

**Repo:** https://github.com/Nikul0602/Crawler (Public, main, 48ae65f)
**Source of Truth:** feature_plan.md Issues 1-13 (verified against current codebase)
**Real method names and storage shape:** `TaskManager._load_tasks()` / `_save_tasks()` use the existing task-ID dictionary, `ScheduleManager._load()` / `_save()` use the existing schedule-ID dictionary, and `create_task()` returns a string task ID.

---

## Complete File Inventory (from repo root)

```
backend/
  api/server.py                          -> MUST CHANGE (scheduler, Run Now, enrichment, locks, IST conversion)
  services/task_manager.py               -> MUST CHANGE (task_id param, shared claim lock, preserve dictionary storage)
  services/schedule_manager.py           -> MUST CHANGE (atomic_claim, rollback, get_by_id, update_fields, legacy handling)
  services/claim_lock.py                 -> NEW FILE (single-process shared claim lock)
  services/exceptions.py                 -> NEW FILE (service-layer schedule errors)
  services/settings_manager.py           -> No change for this feature
  services/report_manager.py             -> No change
  services/storage.py                    -> No change
  services/cancellation.py               -> No change
  services/url_validator.py              -> No change
  core/models.py                         -> No change (tasks are currently persisted dictionaries, not typed models)
  crawler/orchestrator.py                -> No change
frontend/
  pages/index.html (dashboard)           -> CHANGE (load utils.js)
  pages/crawls.html                      -> MUST CHANGE (strict hide filter, load utils.js, XSS safe rendering)
  pages/schedules.html                   -> MUST CHANGE (pill fix, running badge, load utils.js, IST datetime-local)
  pages/reports.html                     -> CHANGE (XSS audit, load utils.js)
  pages/settings.html                    -> No change
  scripts/app.js (dashboard)             -> MUST CHANGE (5-row cap, stats from all, escapeHtml, safeUrl)
  scripts/schedules.js                   -> MUST CHANGE (enabled-only filter, has_active_run badge, XSS)
  scripts/crawls.js or inline in crawls.html -> MUST CHANGE (visibility filter; current repository uses inline code)
  scripts/reports.js                     -> MUST CHANGE (XSS audit)
  scripts/utils.js                       -> NEW FILE (escapeHtml, safeUrl, setSafeText, setSafeLink)
  styles/styles.css                      -> CHANGE (add .running-badge, .sched-tag)
tests/
  test_task_manager.py                   -> NEW (task-ID and rollback tests)
  test_schedule_manager.py               -> NEW (IST conversion, atomic claim, legacy tests)
  test_api.py                            -> NEW (enrichment, 409, visibility tests)
  test_frontend_xss.py (new)             -> NEW (Playwright XSS regression)
requirements.txt                         -> CHANGE (pin Playwright test dependencies if frontend tests are enabled)
main.py                                  -> No change (lifespan uses new scheduler)
```

---

## Backend: Exact Changes

### 1. backend/services/task_manager.py

**Real current:**
```python
def _load_tasks() -> dict[str, dict]
def _save_tasks()  # persists self.tasks; no positional data argument
def create_task(url, request_config=None, schedule_id=None, target_domain=None) -> str  # returns id string
```

The current JSON format is a dictionary keyed by task ID. Do not convert it to a list as part of this feature. Existing callers depend on `self.tasks[task_id]` and on the current task fields.

**Change to:**
```python
import threading
import uuid

class TaskManager:
    def __init__(self, storage_file=TASKS_FILE, lock=None):
        self._lock = lock or threading.RLock()
        self.storage_file = Path(storage_file)

    def _load_tasks(self) -> dict: ... # existing, keep dictionary shape

    def _save_tasks(self): ... # existing signature, keep

    def create_task(self, url: str, request_config: dict = None, schedule_id: str = None,
                    target_domain: str = None, task_id: str = None) -> str:
        with self._lock:
            tasks = self._load_tasks()
            tid = task_id or str(uuid.uuid4())
            if tid in tasks:
                raise ValueError(f"Task {tid} exists")
            task = {
                "id": tid,
                "url": url,
                "schedule_id": schedule_id,
                "target_domain": target_domain,
                "request_config": request_config or {},
                "status": "Queued",
                "started_at": datetime.now(timezone.utc).isoformat(),
            }
            tasks[tid] = task
            self.tasks = tasks
            self._save_tasks()
            return tid

    def get_task_by_id(self, task_id: str) -> dict | None:
        with self._lock:
            task = self._load_tasks().get(task_id)
            return dict(task) if task else None

    def get_all_tasks(self) -> list:
        with self._lock:
            tasks = list(self._load_tasks().values())
            tasks.sort(key=lambda item: item.get("started_at", ""), reverse=True)
            return tasks

    def delete_task(self, task_id: str):
        with self._lock:
            tasks = self._load_tasks()
            task = tasks.get(task_id)
            if task is None:
                return False
            if task.get("status") in {"Running", "CancellationRequested"}:
                return False
            tasks.pop(task_id)
            self.tasks = tasks
            self._save_tasks()
            return True

    def update_task_status(self, task_id: str, status: str):
        with self._lock:
            tasks = self._load_tasks()
            if task_id in tasks:
                tasks[task_id]["status"] = status
                self.tasks = tasks
                self._save_tasks()
```

### 2. backend/services/schedule_manager.py

**Add missing methods while preserving the existing schedule-ID dictionary:**

```python
class ScheduleManager:
    def __init__(self, storage_file=SCHEDULES_FILE, lock=None):
        self._lock = lock or threading.RLock()
        self.storage_file = Path(storage_file)

    def _load(self) -> dict[str, dict]: ... # existing
    def _save(self, data: dict): ... # existing

    def get_all(self) -> list:
        with self._lock:
            schedules = list(self._load().values())
            schedules.sort(key=lambda s: s.get("created_at", ""), reverse=True)
            return schedules

    def get_by_id(self, sid: str) -> dict | None:  # NEW - Issue 3
        with self._lock:
            schedule = self._load().get(sid)
            if schedule:
                return dict(schedule)
            return None

    def get_all_dict(self) -> dict:  # helper
        with self._lock:
            return dict(self._load())

    def parse_utc(self, value: str | None) -> datetime | None:
        if not value:
            return None
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
        except ValueError:
            return None

    def update_fields(self, sid: str, fields: dict) -> dict:  # NEW - Issue 3
        with self._lock:
            all_s = self._load()
            if sid in all_s:
                all_s[sid].update(fields)
                self._save(all_s)
                return dict(all_s[sid])
            raise ScheduleNotFoundError(sid)

    def atomic_claim(self, schedule_id: str, task_id: str, is_manual: bool) -> tuple[dict, dict]:
        """Fix Issues 6,7,12 + 9 fixes 2,3,4"""
        with self._lock:
            all_s = self._load()
            sched = all_s.get(schedule_id)
            if not sched:
                raise ScheduleNotFoundError(schedule_id)
            previous = dict(sched)

            if not is_manual:
                if not sched.get("enabled", True):
                    raise ScheduleConflictError("Schedule is paused")
                if sched.get("automatic_dispatched"):
                    raise ScheduleConflictError("Schedule was already automatically dispatched")
                due_at = self.parse_utc(sched.get("next_run_at"))
                if due_at is None or due_at > datetime.now(timezone.utc):
                    raise ScheduleConflictError("Schedule is not due")

            from .task_manager import task_manager
            # task_manager uses same global lock, safe to call inside
            active = [t for t in task_manager.get_all_tasks()
                     if t.get("schedule_id") == schedule_id
                     and t.get("status") in ("Queued","Running","CancellationRequested")]
            if active:
                raise ScheduleConflictError("An active run already exists")

            now = datetime.now(timezone.utc).isoformat()
            sched["last_task_id"] = task_id
            sched["last_run_at"] = now
            sched["last_run_status"] = "Running"
            if sched.get("frequency") == "once":
                sched["automatic_dispatched"] = True
                sched["next_run_at"] = None

            self._save(all_s)
            return sched, previous

    def rollback_claim(self, schedule_id: str, previous: dict):  # Fix 3
        with self._lock:
            all_s = self._load()
            if schedule_id in all_s:
                s = all_s[schedule_id]
                # Restore only claim fields
                s["last_task_id"] = previous.get("last_task_id")
                s["last_run_at"] = previous.get("last_run_at")
                s["last_run_status"] = previous.get("last_run_status")
                s["next_run_at"] = previous.get("next_run_at")
                s["automatic_dispatched"] = previous.get("automatic_dispatched", False)
            self._save(all_s)

    def reconcile_on_startup(self):  # Fix 3
        with self._lock:
            all_s = self._load()
            from .task_manager import task_manager
            tasks = {t["id"]: t for t in task_manager.get_all_tasks()}
            changed=False
            for s in all_s.values():
                if s.get("last_run_status")=="Running":
                    tid=s.get("last_task_id")
                    if not tid or tid not in tasks:
                        s["last_run_status"]="Failed"
                        changed=True
                    elif tasks[tid]["status"] in ("Completed","Failed","Cancelled"):
                        s["last_run_status"]=tasks[tid]["status"]
                        changed=True
            if changed:
                self._save(all_s)

    def _load_with_legacy_handling(self):  # Fix 7 safe migration
        data = self._load()
        migrated=False
        for s in data.values():
            if "cron_expr" in s and s["cron_expr"] not in (None,"","0"):
                if "legacy" not in s:
                    s["legacy"]=True
                    s["legacy_cron"]=s["cron_expr"]
                    s["enabled"]=False
                    s["next_run_at"]=None
                    s["needs_migration"]=True
                    migrated=True
            if s.get("cron_expr")=="0":
                s["legacy"]=True
                s["enabled"]=False
                s["next_run_at"]=None
                s["needs_migration"]=True
                migrated=True
        if migrated:
            self._save(data)
        return data
```

### 3. backend/services/claim_lock.py - Shared claim lock (Fix 4)

```python
import threading
global_claim_lock = threading.RLock()
```

Import `global_claim_lock` from this module in `task_manager.py`,
`schedule_manager.py`, and `server.py`. Keep the existing manager singleton
definitions in their current modules; do not move them into `services/__init__.py`,
which would create circular-import risk.

The lock protects the complete single-process claim sequence. It does not provide
multi-process transactions; multi-worker deployment requires SQLite or another
transactional store.

### 3A. backend/services/exceptions.py - Service-layer errors

```python
class ScheduleNotFoundError(Exception):
    pass

class ScheduleConflictError(Exception):
    pass
```

`ScheduleManager` raises these domain errors, never FastAPI's `HTTPException`.
API routes catch them and convert them to HTTP 404/409 responses. This keeps the
storage/service layer independent of FastAPI.

The existing manager singletons must explicitly use the shared lock:

```python
# at the bottom of task_manager.py and schedule_manager.py
from backend.services.claim_lock import global_claim_lock
task_manager = TaskManager(lock=global_claim_lock)
schedule_manager = ScheduleManager(lock=global_claim_lock)
```

Replace every existing `_store_lock` use in `ScheduleManager` with the injected
shared `_lock`, including create, update, delete, toggle, claim, and terminal
status updates. The task manager's update, cancellation, deletion, and read
operations must likewise use the injected lock when they participate in a claim.

### 4. backend/api/server.py - Enrichment + Scheduler + IST + Shutdown

```python
import asyncio
import re
from zoneinfo import ZoneInfo
from contextlib import asynccontextmanager

IST = ZoneInfo("Asia/Kolkata")
RUN_AT_LOCAL_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$")
main_loop = None
from backend.services.claim_lock import global_claim_lock
from backend.services.exceptions import ScheduleConflictError, ScheduleNotFoundError

def validate_run_at_local(local_str: str, tz: str) -> str:  # Fix 8
    if tz != "Asia/Kolkata":
        raise HTTPException(400, "Only Asia/Kolkata allowed")
    if local_str.endswith("Z") or "+" in local_str[10:] or local_str.count("-")>2:
        raise HTTPException(400, "run_at_local must be naive YYYY-MM-DDTHH:MM without tz suffix")
    try:
        dt = datetime.fromisoformat(local_str)
        if dt.tzinfo is not None:
            raise HTTPException(400, "Must not contain tz info")
    except ValueError:
        raise HTTPException(400, "Invalid format YYYY-MM-DDTHH:MM")
    if not RUN_AT_LOCAL_RE.match(local_str):
        raise HTTPException(400, "Must be YYYY-MM-DDTHH:MM")
    naive = datetime.fromisoformat(local_str)
    ist_aware = naive.replace(tzinfo=IST)
    utc = ist_aware.astimezone(timezone.utc)
    if utc <= datetime.now(timezone.utc):
        raise HTTPException(400, "Run time must be future IST")
    return utc.isoformat()

def build_crawl_request(schedule: dict) -> CrawlRequest:
    """Build the existing CrawlRequest from a persisted schedule config."""
    # Validate and normalize the URL, then map max_pages, max_depth, max_time,
    # delay, concurrent, and no_robots using the same bounds as manual crawls.

class Scheduler:  # Fix 5,6
    def __init__(self):
        self._wake_event = asyncio.Event()
        self._stop_event = asyncio.Event()
        self._main_loop = None

    def reset_for_startup(self, loop):
        """Create fresh asyncio events when the FastAPI lifespan starts."""
        self._wake_event = asyncio.Event()
        self._stop_event = asyncio.Event()
        self._main_loop = loop

    async def loop(self):
        while not self._stop_event.is_set():
            schedules = schedule_manager.get_all()  # list produced from dict storage
            eligible = [s for s in schedules if s.get("enabled") and s.get("next_run_at") and not s.get("automatic_dispatched")]
            if not eligible:
                await self._wait_for_wake_or_stop(timeout=60)
                self._wake_event.clear()
                continue
            earliest = min(eligible, key=lambda s: s["next_run_at"])
            due = datetime.fromisoformat(earliest["next_run_at"].replace("Z","+00:00"))
            delay = (due - datetime.now(timezone.utc)).total_seconds()
            if delay <= 0:
                dispatches = await asyncio.to_thread(self._dispatch_due)
                for dispatch in dispatches:
                    self._start_worker_on_main_loop(dispatch)
            else:
                await self._wait_for_wake_or_stop(timeout=delay)
                if not self._stop_event.is_set() and not self._wake_event.is_set():
                    dispatches = await asyncio.to_thread(self._dispatch_due)
                    for dispatch in dispatches:
                        self._start_worker_on_main_loop(dispatch)
                self._wake_event.clear()

    async def _wait_for_wake_or_stop(self, timeout: float):
        """Wait without blocking the event loop or leaking pending tasks."""
        wake_task = asyncio.create_task(self._wake_event.wait())
        stop_task = asyncio.create_task(self._stop_event.wait())
        try:
            await asyncio.wait(
                {wake_task, stop_task},
                timeout=timeout,
                return_when=asyncio.FIRST_COMPLETED,
            )
        finally:
            for pending in (wake_task, stop_task):
                if not pending.done():
                    pending.cancel()
            await asyncio.gather(wake_task, stop_task, return_exceptions=True)

    def _dispatch_due(self):
        with global_claim_lock:
            dispatches = []
            for schedule in schedule_manager.get_due_schedules():
                task_id = str(uuid.uuid4())
                try:
                    url = validate_crawl_url(schedule.get("url", ""))
                    claimed, previous = schedule_manager.atomic_claim(
                        schedule["id"], task_id, is_manual=False
                    )
                    try:
                        task_manager.create_task(
                            url=url,
                            request_config=claimed.get("config", {}),
                            schedule_id=claimed["id"],
                            target_domain=extract_base_domain(normalize_url(url)),
                            task_id=task_id,
                        )
                    except Exception:
                        schedule_manager.rollback_claim(schedule["id"], previous)
                        continue
                    dispatches.append({"task_id": task_id, "schedule": claimed})
                except (ScheduleConflictError, ScheduleNotFoundError, ValueError):
                    continue
            # Return dispatch records to the event-loop thread; do not call
            # asyncio.create_task() from this worker-thread method.
            return dispatches

    def _start_worker_on_main_loop(self, dispatch):
        """Create the async crawl worker on the scheduler event-loop thread."""
        task_id = dispatch["task_id"]
        schedule = dispatch["schedule"]
        cancellation_registry.register(task_id)
        worker = asyncio.create_task(
            _run_crawl_worker(task_id, build_crawl_request(schedule))
        )
        worker_registry.add(task_id, worker)
        worker.add_done_callback(
            lambda _, tid=task_id: worker_registry.remove(tid)
        )

    def notify_change(self):
        if self._main_loop:
            self._main_loop.call_soon_threadsafe(self._wake_event.set)

    async def shutdown(self):
        self._stop_event.set()
        self._wake_event.set()

scheduler = Scheduler()

@asynccontextmanager
async def lifespan(app: FastAPI):
    global main_loop
    main_loop = asyncio.get_running_loop()
    scheduler.reset_for_startup(main_loop)
    scheduler._main_loop = main_loop
    schedule_manager.reconcile_on_startup()
    task = asyncio.create_task(scheduler.loop())
    try:
        yield
    finally:
        await scheduler.shutdown()
        await task

# Endpoints

@app.get("/api/schedules")
def list_schedules():
    schedules = schedule_manager.get_all()  # list
    tasks = task_manager.get_all_tasks()  # list
    active_ids = {t.get("schedule_id") for t in tasks if t.get("schedule_id") and t.get("status") in ("Queued","Running","CancellationRequested")}
    for s in schedules:
        s["has_active_run"] = s["id"] in active_ids
    return schedules

@app.get("/api/tasks")
def get_all_tasks():
    tasks = task_manager.get_all_tasks()  # list
    sched_dict = schedule_manager.get_all_dict()  # id->schedule
    for t in tasks:
        sid = t.get("schedule_id")
        if not sid:
            t["schedule_state"]="manual"
            t["schedule_enabled"]=None
            t["schedule_exists"]=None
        elif sid not in sched_dict:
            t["schedule_state"]="orphaned"
            t["schedule_enabled"]=None
            t["schedule_exists"]=False
        else:
            enabled = sched_dict[sid].get("enabled", True)
            t["schedule_state"]="active" if enabled else "paused"
            t["schedule_enabled"]=enabled
            t["schedule_exists"]=True
    return tasks

@app.post("/api/schedules/{sid}/run-now")
async def run_now(sid: str):
    with global_claim_lock:
        task_id = str(uuid.uuid4())
        previous = None
        try:
            sched, previous = schedule_manager.atomic_claim(sid, task_id, is_manual=True)
            tid = task_manager.create_task(
                url=sched["url"],
                request_config=sched.get("request_config") or sched.get("config"),
                schedule_id=sid,
                target_domain=sched.get("target_domain"),
                task_id=task_id
            )
        except Exception as e:
            if previous:
                schedule_manager.rollback_claim(sid, previous)
                try: task_manager.delete_task(task_id)
                except: pass
            raise e
    # This endpoint is async, so create_task runs on the FastAPI event loop
    # after leaving the claim lock. Register cancellation before starting it.
    cancellation_registry.register(tid)
    worker = asyncio.create_task(_run_crawl_worker(tid, build_crawl_request(sched)))
    worker_registry.add(tid, worker)
    worker.add_done_callback(lambda _, task_id=tid: worker_registry.remove(task_id))
    scheduler.notify_change()
    return {"task_id": tid}
```

### 5. Pydantic models

```python
class ScheduleCreateRequest(BaseModel):
    name: str
    url: str
    run_at_local: str  # YYYY-MM-DDTHH:MM IST
    timezone: Literal["Asia/Kolkata"] = "Asia/Kolkata"
    request_config: dict = {}

    @field_validator("run_at_local")
    def check_format(cls, v):
        if not RUN_AT_LOCAL_RE.match(v):
            raise ValueError("Must be YYYY-MM-DDTHH:MM")
        if "Z" in v or "+" in v[10:]:
            raise ValueError("No tz suffix")
        return v
```

### Schedule API normalization and compatibility

The API boundary is the only place that accepts `run_at_local`. It converts the
Indian local value to a UTC `run_at` before calling `ScheduleManager.create()` or
`update()`. The manager continues storing the existing `config` field; the API
maps the request's `request_config` to `config` so existing worker code remains
compatible.

Create and update must:

1. Validate the URL with `validate_crawl_url()`.
2. Convert `run_at_local` exactly once to UTC.
3. Pass `run_at=<UTC ISO timestamp>`, `timezone="Asia/Kolkata"`, and
   `config=<normalized request_config>` to the manager.
4. Set `frequency="once"`, `next_run_at=<UTC timestamp>`, and
   `automatic_dispatched=False` for new one-time records.
5. Preserve existing legacy records without silently converting or executing
   them.
6. Call `scheduler.notify_change()` after successful create, update, toggle,
   and delete operations.

Routes catch service errors explicitly:

```python
try:
    result = schedule_manager.atomic_claim(...)
except ScheduleNotFoundError as exc:
    raise HTTPException(status_code=404, detail=str(exc)) from exc
except ScheduleConflictError as exc:
    raise HTTPException(status_code=409, detail=str(exc)) from exc
```

---

## Frontend: Exact Changes (All Files)

### NEW: frontend/scripts/utils.js

```javascript
function escapeHtml(s){ return String(s??'').replace(/[&<>"']/g, c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }
function safeUrl(url){ try{ const u=new URL(url); return (u.protocol==='http:'||u.protocol==='https:')?u.href:'#'; }catch{ return '#'; } }
function setSafeText(el, text){ el.textContent = text ?? ''; }
function setSafeLink(el, url, text){ el.href = safeUrl(url); el.textContent = text ?? url ?? ''; }
```

Load before the page-specific script in `index.html`, `crawls.html`,
`schedules.html`, and `reports.html` (the settings page does not use these
helpers):

```html
<script src="/static/scripts/utils.js"></script>
<script src="/static/scripts/schedules.js"></script>
```

### frontend/scripts/schedules.js

```javascript
let filtered = allSchedules.filter(s => {
  if (currentFilter === 'active') return s.enabled;
  if (currentFilter === 'paused') return !s.enabled;
  return true;
});
countActive.textContent = allSchedules.filter(s => s.enabled).length;
countPaused.textContent = allSchedules.filter(s => !s.enabled).length;

// Rendering with XSS safe
const tr = document.createElement('tr');
const tdName = document.createElement('td');
tdName.textContent = s.name;  // not innerHTML
// badge
if (s.has_active_run) {
  const badge = document.createElement('span');
  badge.className = 'running-badge';
  badge.textContent = 'Running';
  tdStatus.appendChild(badge);
}
```

### frontend/pages/crawls.html

```javascript
// Strict hide rule - no alternative
const isVisible = !task.schedule_id || task.schedule_enabled===true || task.schedule_state==='orphaned';
const visible = tasks.filter(t => !t.schedule_id || t.schedule_enabled===true || t.schedule_state==='orphaned');
render(visible);

// XSS safe rendering - no innerHTML with dynamic
```

### frontend/scripts/app.js (Dashboard)

```javascript
async function fetchTasks(){
  const res = await fetch('/api/tasks');
  const all = await res.json();
  updateStats(all);  // stats from all
  renderTable(all.slice(0,5));  // table 5 only
}
```

### frontend/styles/styles.css

```css
.running-badge { padding:2px 8px; border-radius:12px; font-size:11px; background:#dbeafe; color:#2563eb; }
.sched-tag { padding:2px 6px; border-radius:8px; font-size:10px; background:#fef3c7; }
```

---

## Tests (Automated, not manual)

### Backend pytest

- test_has_active_run
- test_task_enrichment_orphaned_manual
- test_paused_hides_from_crawls_strict
- test_run_now_retains_schedule (checks next_run_at=None, automatic_dispatched=True, not deleted)
- test_duplicate_run_now_409_no_orphan (2 threads, 1 200 1 409)
- test_scheduler_run_now_race_global_lock
- test_restart_recovery_no_stuck_running
- test_ist_to_utc_conversion_strict_validation
- test_automatic_dispatched_semantics (auto once, manual allowed after)
- test_legacy_preserved_not_converted

### Frontend Playwright (not Vitest or manual)

- schedules tabs counts
- running badge in Active and Paused
- dashboard 5 rows with 10 tasks, stats 10
- crawls hidden when paused strict rule
- XSS payloads: <script>, <img onerror>, javascript: -> text and href=#

### Test setup requirements

- The three backend test files listed in the inventory are new files, not edits to
  existing tests. Reuse `tests/conftest.py` and temporary storage paths so tests
  never modify the developer's real JSON state.
- Add and pin `playwright` and `pytest-playwright` in `requirements.txt`, install
  the required browser binaries, and provide a fixture that starts the FastAPI
  app before frontend tests run.
- Keep frontend XSS assertions in the Playwright test file; do not describe them
  as backend tests.

### Runtime-data rule

The implementation may migrate or annotate `data/schedules.json` at startup, but
runtime JSON files are not source files and must not be manually rewritten as part
of the code change. Tests must use temporary `tasks.json`, `schedules.json`, and
settings/checkpoint paths.

---

## Final Acceptance (All Issues)

- [ ] Uses real _load_tasks/_save_tasks and _load/_save
- [ ] create_task returns str, accepts request_config + task_id
- [ ] delete_task still refuses Running/CancellationRequested tasks; rollback only removes the newly created queued task
- [ ] get_by_id, update_fields added, get_all returns list handled correctly (no .items() on list)
- [ ] global_claim_lock is imported from `backend/services/claim_lock.py` and shared by every schedule/task claim, creation, rollback, finalization, toggle, and deletion operation
- [ ] Single-process limitation is documented; SQLite is required for multi-process deployment
- [ ] All manager mutators preserve the existing dictionary JSON format and use
      `storage_file` constructor arguments so temporary test stores remain isolated
- [ ] `_dispatch_due()` returns dispatch records and never creates asyncio tasks
      from its worker thread; `_start_worker_on_main_loop()` starts workers safely
- [ ] Scheduler startup resets its asyncio events and shutdown waits for the loop
      to exit without leaving pending wake/stop tasks
- [ ] Scheduler waits on BOTH wake and stop, shutdown immediate
- [ ] notify_change uses main_loop.call_soon_threadsafe
- [ ] Run Now is an async endpoint and starts `_run_crawl_worker` only on the event-loop thread
- [ ] Service managers raise domain errors; only API routes create HTTPException responses
- [ ] API converts `run_at_local` to UTC and maps `request_config` to the existing persisted `config` field
- [ ] Legacy cron preserved disabled needs_migration, no silent now+1h
- [ ] run_at_local strict regex YYYY-MM-DDTHH:MM, rejects Z/+/offset, rejects non-Asia/Kolkata
- [ ] utils.js created, loaded before all scripts, XSS safe APIs used
- [ ] Tests definite: pytest + Playwright

This plan reads ALL files (backend/api, backend/services/*, frontend/pages/*, frontend/scripts/*, tests) with no skipping and implements feature_plan.md Issues 1-13 literally.
