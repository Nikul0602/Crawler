from backend.api.routes import select_router
router = select_router("system", ("get_storage", "clear_checkpoint", "clear_task_checkpoint"))
