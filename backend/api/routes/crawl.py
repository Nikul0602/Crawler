from backend.api.routes import select_router
router = select_router("crawl", ("login", "start_crawl"))
