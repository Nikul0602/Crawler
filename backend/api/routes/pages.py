from fastapi import APIRouter
from fastapi.responses import HTMLResponse
from backend.paths import FRONTEND_DIR

router = APIRouter(tags=["pages"])


def _serve(filename: str) -> str:
    with open(FRONTEND_DIR / "pages" / filename, "r", encoding="utf-8") as file:
        return file.read()


for _path, _filename in (("/login", "login.html"), ("/", "home.html"), ("/dashboard", "index.html"), ("/crawls", "crawls.html"), ("/reports", "reports.html"), ("/schedules", "schedules.html"), ("/settings", "settings.html")):
    router.add_api_route(_path, lambda filename=_filename: _serve(filename), methods=["GET"], response_class=HTMLResponse)
