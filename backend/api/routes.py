"""HTTP route registration kept separate from application construction.

Handlers resolve their compatibility state from ``backend.api.server`` at call
time so existing integrations that replace manager singletons continue to work.
"""

import hmac
import re
import uuid
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse

from backend.api.schemas import (
    CrawlRequest, LoginRequest, ScheduleCreateRequest, ScheduleUpdateRequest,
    SettingsUpdateRequest,
)

router = APIRouter()

_CHECKPOINT_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,127}$")


def _s():
    from backend.api import server
    return server


@router.get("/api/auth/status")
def auth_status(request: Request):
    s = _s()
    expected = s.configured_token()
    demo = s.demo_mode_enabled()
    return {
        "auth_required": bool(expected),
        "authenticated": s.is_authenticated(request) if expected else (not demo),
        "demo_mode": demo,
    }


@router.post("/api/auth/login")
def login(req: LoginRequest, request: Request):
    s = _s(); expected = s.configured_token()
    if not expected:
        return {"authenticated": True, "auth_required": False}
    if not hmac.compare_digest(req.token, expected):
        raise HTTPException(status_code=401, detail="Invalid token")
    session_id = s.create_session(expected)
    response = JSONResponse({"authenticated": True, "auth_required": True})
    response.set_cookie(
        s.SESSION_COOKIE,
        session_id,
        httponly=True,
        samesite="strict",
        secure=s.cookie_should_be_secure(request),
        max_age=s.session_ttl_seconds(),
        path="/",
    )
    return response


@router.post("/api/crawl")
async def start_crawl(req: CrawlRequest, background_tasks: BackgroundTasks):
    s = _s()
    queued = sum(1 for task in s.task_manager.get_all_tasks() if task.get("status") == "Queued")
    if queued >= s.MAX_QUEUED_CRAWLS:
        raise HTTPException(status_code=429, detail="Crawl queue is full")
    try:
        req.url = s.validate_crawl_url(req.url)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    defaults = s.settings_manager.get_effective_crawler_config()
    names = ("max_pages", "max_depth", "max_time", "delay", "concurrent",
             "max_discovered_urls", "timeout", "cancellation_grace_seconds")
    request_config = {name: getattr(req, name) if getattr(req, name) is not None else defaults[name] for name in names}
    request_config["no_robots"] = req.no_robots if req.no_robots is not None else defaults["no_robots"]
    req = CrawlRequest(url=req.url, **request_config)
    target_domain = s.extract_base_domain(s.normalize_url(req.url))
    task_id = s.task_manager.create_task(req.url, request_config=request_config, target_domain=target_domain)
    s.cancellation_registry.register(task_id)
    background_tasks.add_task(s._run_crawl_worker, task_id, req)
    return {"task_id": task_id, "message": "Crawling started"}


@router.get("/api/tasks")
def get_all_tasks(limit: int | None = Query(default=None, ge=1, le=1000)):
    s = _s()
    with s.global_claim_lock:
        tasks = s.task_manager.get_all_tasks(); schedules = s.schedule_manager.get_all_dict()
    for task in tasks:
        sid = task.get("schedule_id")
        if not sid:
            task.update(schedule_state="manual", schedule_enabled=None, schedule_exists=False)
        elif sid not in schedules:
            task.update(schedule_state="orphaned", schedule_enabled=None, schedule_exists=False)
        else:
            enabled = bool(schedules[sid].get("enabled", True))
            task.update(schedule_state="active" if enabled else "paused", schedule_enabled=enabled, schedule_exists=True)
    return tasks if limit is None else tasks[:limit]


@router.post("/api/tasks/cleanup")
def cleanup_tasks():
    s = _s(); settings = s.settings_manager._load_raw()
    removed = s.task_manager.cleanup(retention_days=int(settings.get("task_retention_days", 30)), retention_max=int(settings.get("task_retention_max", 500)))
    return {"success": True, "removed": removed}


@router.get("/api/tasks/{task_id}")
def get_task(task_id: str):
    task = _s().task_manager.get_task(task_id)
    if not task: raise HTTPException(status_code=404, detail="Task not found")
    return task


@router.get("/api/status/{task_id}")
def get_status(task_id: str):
    return get_task(task_id)


@router.post("/api/tasks/{task_id}/cancel", status_code=202)
def cancel_task(task_id: str):
    s = _s(); task = s.task_manager.get_task(task_id)
    if not task: raise HTTPException(status_code=404, detail="Task not found")
    if task.get("status") in {"Completed", "Failed", "Cancelled"}:
        raise HTTPException(status_code=409, detail="Task is no longer active")
    s.task_manager.update_task(task_id, status="CancellationRequested")
    if not s.cancellation_registry.request(task_id): s.cancellation_registry.register(task_id).set()
    return {"task_id": task_id, "status": "CancellationRequested"}


@router.post("/api/tasks/{task_id}/rerun")
async def rerun_task(task_id: str, background_tasks: BackgroundTasks):
    s = _s(); original = s.task_manager.get_task(task_id)
    if not original: raise HTTPException(status_code=404, detail="Task not found")
    try: url = s.validate_crawl_url(original["url"])
    except ValueError as exc: raise HTTPException(status_code=422, detail=str(exc)) from exc
    cfg = s.task_manager.rerun_task(task_id) or {}
    req = CrawlRequest(url=url, max_pages=cfg.get("max_pages", s.DEFAULTS.max_pages), max_depth=cfg.get("max_depth", s.DEFAULTS.max_depth), max_time=cfg.get("max_time", s.DEFAULTS.max_time), delay=cfg.get("delay", s.DEFAULTS.delay), concurrent=cfg.get("concurrent", s.DEFAULTS.concurrent), max_discovered_urls=cfg.get("max_discovered_urls", s.DEFAULTS.max_discovered_urls), timeout=cfg.get("timeout", s.DEFAULTS.timeout), cancellation_grace_seconds=cfg.get("cancellation_grace_seconds", s.DEFAULTS.cancellation_grace_seconds), no_robots=cfg.get("no_robots", False))
    new_id = s.task_manager.create_task(url, request_config=cfg, target_domain=s.extract_base_domain(s.normalize_url(url)))
    s.cancellation_registry.register(new_id); background_tasks.add_task(s._run_crawl_worker, new_id, req)
    return {"task_id": new_id, "message": "Re-run started"}


@router.delete("/api/tasks/{task_id}")
def delete_task(task_id: str):
    s = _s(); task = s.task_manager.get_task(task_id)
    if not task: raise HTTPException(status_code=404, detail="Task not found")
    if task.get("status") in {"Running", "CancellationRequested"}: raise HTTPException(status_code=409, detail="Cannot delete an active task")
    return {"success": s.task_manager.delete_task(task_id)}


@router.get("/api/reports")
def list_reports(): return _s().report_manager.get_all_summaries()


@router.get("/api/reports/{domain}")
def get_report(domain: str):
    detail = _s().report_manager.get_report_detail(domain)
    if detail is None: raise HTTPException(status_code=404, detail="Report not found")
    return detail


@router.get("/api/reports/{domain}/pages")
def get_report_pages(domain: str, offset: int = Query(default=0, ge=0), limit: int = Query(default=25, ge=1, le=100), query: str = Query(default="")):
    result = _s().report_manager.get_pages(domain, offset=offset, limit=limit, query=query)
    if result is None: raise HTTPException(status_code=404, detail="Report not found")
    return result


@router.delete("/api/reports/{domain}")
def delete_report(domain: str):
    s = _s(); active = s.task_manager.get_active_domains()
    if domain in active: raise HTTPException(status_code=409, detail="Cannot delete report while crawl is active")
    with s._report_lock(domain): deleted = s.report_manager.delete_report(domain, active)
    if not deleted: raise HTTPException(status_code=404, detail="Report not found or invalid domain")
    return {"success": True}


@router.get("/api/reports/{domain}/download")
def download_report(domain: str, format: str = Query(default="json")):
    s = _s(); report_dir = s.report_manager.get_report_dir(domain)
    if report_dir is None: raise HTTPException(status_code=404, detail="Report not found")
    if format not in {"markdown", "json", "csv"}: raise HTTPException(status_code=422, detail="Unsupported report format")
    if format == "csv":
        stream = s.report_manager.stream_csv(domain)
        if stream is None: raise HTTPException(status_code=404, detail="Report not found")
        return StreamingResponse(stream, media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="{domain}_pages.csv"'})
    filename, media = (("report.md", "text/markdown") if format == "markdown" else ("data.json", "application/json"))
    path = report_dir / filename
    if not path.exists(): raise HTTPException(status_code=404, detail=f"{filename} not found")
    return StreamingResponse(open(path, "rb"), media_type=media, headers={"Content-Disposition": f'attachment; filename="{domain}_{filename}"'})


@router.get("/api/schedules")
def list_schedules():
    s = _s()
    with s.global_claim_lock: schedules = s.schedule_manager.get_all(); active = s.task_manager.get_active_schedule_ids()
    for item in schedules: item["has_active_run"] = item.get("id") in active
    return schedules


@router.post("/api/schedules")
def create_schedule(req: ScheduleCreateRequest):
    s = _s()
    if not req.url: raise HTTPException(status_code=422, detail="URL is required")
    try: url = s.validate_crawl_url(req.url)
    except ValueError as exc: raise HTTPException(status_code=422, detail=str(exc))
    try: result = s.schedule_manager.create({"name": req.name, "url": url, "run_at": s.validate_run_at_local(req.run_at_local, req.timezone), "timezone": "Asia/Kolkata", "config": req.request_config or {}})
    except ValueError as exc: raise HTTPException(status_code=422, detail=str(exc))
    s.scheduler.notify_change(); return result


@router.put("/api/schedules/{sched_id}")
def update_schedule(sched_id: str, req: ScheduleUpdateRequest):
    s = _s(); payload = {}
    try:
        if req.name is not None: payload["name"] = req.name
        if req.url: payload["url"] = s.validate_crawl_url(req.url)
        if req.request_config is not None: payload["config"] = req.request_config
    except ValueError as exc: raise HTTPException(status_code=422, detail=str(exc))
    if req.run_at_local is not None: payload.update(run_at=s.validate_run_at_local(req.run_at_local, req.timezone), timezone="Asia/Kolkata")
    try: result = s.schedule_manager.update(sched_id, payload)
    except ValueError as exc: raise HTTPException(status_code=422, detail=str(exc))
    if result is None: raise HTTPException(status_code=404, detail="Schedule not found")
    s.scheduler.notify_change(); return result


@router.post("/api/schedules/{sched_id}/toggle")
def toggle_schedule(sched_id: str):
    s = _s(); result = s.schedule_manager.toggle(sched_id)
    if result is None: raise HTTPException(status_code=404, detail="Schedule not found")
    s.scheduler.notify_change(); return result


@router.delete("/api/schedules/{sched_id}")
def delete_schedule(sched_id: str, cancel_active: bool = Query(default=False)):
    s = _s()
    with s.global_claim_lock:
        if s.schedule_manager.get_by_id(sched_id) is None: raise HTTPException(status_code=404, detail="Schedule not found")
        active = s.task_manager.get_active_tasks_for_schedule(sched_id)
        if active and not cancel_active: raise HTTPException(status_code=409, detail="Schedule has an active crawl; use cancel_active=true to request cancellation")
        for task in active:
            s.task_manager.update_task(task["id"], status="CancellationRequested")
            s.cancellation_registry.request(task["id"])
        deleted = s.schedule_manager.delete(sched_id)
    if not deleted: raise HTTPException(status_code=404, detail="Schedule not found")
    s.scheduler.notify_change(); payload = {"success": True, "cancellation_pending": bool(active), "task_ids": [t["id"] for t in active]}
    return JSONResponse(status_code=202, content=payload) if active else payload


@router.post("/api/schedules/{sched_id}/run-now")
async def run_schedule_now(sched_id: str):
    s = _s(); task_id = str(uuid.uuid4())
    with s.global_claim_lock:
        try: claimed, previous = s.schedule_manager.atomic_claim(sched_id, task_id, is_manual=True)
        except s.ScheduleNotFoundError as exc: raise HTTPException(status_code=404, detail="Schedule not found") from exc
        except s.ScheduleConflictError as exc: raise HTTPException(status_code=409, detail=str(exc)) from exc
        try:
            req = s.build_crawl_request(claimed)
            s.task_manager.create_task(url=req.url, request_config=s._task_config_from_request(req), schedule_id=sched_id, target_domain=s.extract_base_domain(s.normalize_url(req.url)), task_id=task_id)
        except ValueError as exc:
            s.schedule_manager.rollback_claim(sched_id, previous); raise HTTPException(status_code=422, detail=str(exc)) from exc
        except Exception as exc:
            s.schedule_manager.rollback_claim(sched_id, previous); s.task_manager.delete_task(task_id)
            raise HTTPException(status_code=500, detail="Failed to start scheduled crawl") from exc
    s._start_schedule_worker(task_id, req); s.scheduler.notify_change()
    return {"task_id": task_id, "message": "Schedule triggered immediately"}


@router.get("/api/system/storage")
def get_storage():
    s = _s()
    def size(path: Path):
        return round(sum(p.stat().st_size for p in path.rglob("*") if p.is_file() and not p.is_symlink()) / (1024 * 1024), 2) if path.exists() else 0.0
    return {"reports_count": sum(1 for p in s.OUTPUT_DIR.iterdir() if p.is_dir()) if s.OUTPUT_DIR.exists() else 0, "output_size_mb": size(s.OUTPUT_DIR), "data_size_mb": size(s.DATA_DIR), "checkpoint_exists": s.CHECKPOINT_FILE.exists() or any(s.CHECKPOINTS_DIR.glob("*.json")), "checkpoint_path": str(s.CHECKPOINTS_DIR)}


@router.post("/api/system/clear-checkpoint")
def clear_checkpoint():
    s = _s(); s.CHECKPOINTS_DIR.mkdir(parents=True, exist_ok=True); removed = 0
    for path in s.CHECKPOINTS_DIR.glob("*.json"):
        if path.is_file() and not path.is_symlink(): path.unlink(); removed += 1
    if s.CHECKPOINT_FILE.exists(): s.CHECKPOINT_FILE.unlink(); removed += 1
    return {"success": True, "removed": removed}


@router.delete("/api/system/checkpoints/{task_id}")
def clear_task_checkpoint(task_id: str):
    if not _CHECKPOINT_ID_RE.fullmatch(task_id) or ".." in task_id:
        raise HTTPException(status_code=422, detail="Invalid task ID")
    root = _s().CHECKPOINTS_DIR.resolve()
    raw_path = root / f"{task_id}.json"
    if raw_path.is_symlink():
        raise HTTPException(status_code=422, detail="Invalid task ID")
    candidate = raw_path.resolve()
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="Invalid task ID") from exc
    if candidate.is_file():
        candidate.unlink()
        return {"success": True}
    return {"success": False, "message": "Checkpoint not found"}


def _html(filename: str) -> str:
    path = _s().FRONTEND_DIR / "pages" / filename
    with open(path, "r", encoding="utf-8") as file: return file.read()


for _path, _file in (("/login", "login.html"), ("/", "home.html"), ("/dashboard", "index.html"), ("/crawls", "crawls.html"), ("/reports", "reports.html"), ("/schedules", "schedules.html"), ("/settings", "settings.html")):
    router.add_api_route(_path, lambda filename=_file: _html(filename), methods=["GET"], response_class=HTMLResponse)


@router.get("/api/settings")
def get_settings(): return _s().settings_manager.get_settings()


@router.put("/api/settings")
def update_settings(req: SettingsUpdateRequest):
    try: return _s().settings_manager.update_settings(req.model_dump(exclude_none=True))
    except ValueError as exc: raise HTTPException(status_code=422, detail=str(exc))


@router.post("/api/settings/reset")
def reset_settings(): return _s().settings_manager.reset_settings()


def register(app):
    app.include_router(router)
