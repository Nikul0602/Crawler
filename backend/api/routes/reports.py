from backend.api.routes import select_router
router = select_router("reports", ("list_reports", "get_report", "get_report_pages", "delete_report", "download_report"))
