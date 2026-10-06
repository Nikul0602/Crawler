"""Project-level paths shared by backend modules."""

import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

PROJECT_ROOT = Path(__file__).resolve().parent.parent
FRONTEND_DIR = PROJECT_ROOT / "frontend"
OUTPUT_DIR = PROJECT_ROOT / "output"
# CRAWLMASTER_DATA_DIR lets the test-suite redirect all runtime JSON state to a
# temporary directory so tests never touch the developer's real data files.
DATA_DIR = Path(os.environ.get("CRAWLMASTER_DATA_DIR") or (PROJECT_ROOT / "data"))
TASKS_FILE = DATA_DIR / "tasks.json"
SCHEDULES_FILE = DATA_DIR / "schedules.json"
SETTINGS_FILE = DATA_DIR / "settings.json"
CHECKPOINT_FILE = PROJECT_ROOT / "crawl_state.json"
CHECKPOINTS_DIR = DATA_DIR / "checkpoints"
