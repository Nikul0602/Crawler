from backend.api.routes import select_router
router = select_router("settings", ("get_settings", "update_settings", "reset_settings"))
