from backend.api.routes import select_router
router = select_router("tasks", ("get_all_tasks", "cleanup_tasks", "get_task", "get_status", "cancel_task", "rerun_task", "delete_task"))
