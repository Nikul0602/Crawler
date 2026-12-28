from backend.api.routes import select_router
router = select_router("crawl", ("login", "auth_status", "start_crawl"))
