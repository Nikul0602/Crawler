from backend.api.routes import select_router
router = select_router("schedules", ("list_schedules", "create_schedule", "update_schedule", "toggle_schedule", "delete_schedule", "run_schedule_now"))
