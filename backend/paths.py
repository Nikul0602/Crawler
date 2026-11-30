"""Project-level paths shared by backend modules."""

import os
import re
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
LEGACY_CHECKPOINT_FILE = PROJECT_ROOT / "crawl_state.json"


def cli_checkpoint_file(domain: str) -> Path:
    """Return the stable per-domain CLI checkpoint path."""
    safe_domain = re.sub(r"[^a-zA-Z0-9._-]", "_", domain).strip("._") or "unknown"
    return CHECKPOINTS_DIR / f"cli_{safe_domain}.json"


def migrate_legacy_cli_checkpoint(domain: str) -> Path:
    """Migrate a matching root checkpoint, preserving mismatched legacy state."""
    target = cli_checkpoint_file(domain)
    if not target.exists() and LEGACY_CHECKPOINT_FILE.exists():
        try:
            import json
            with LEGACY_CHECKPOINT_FILE.open("r", encoding="utf-8") as handle:
                state = json.load(handle)
            if state.get("domain") == domain:
                target.parent.mkdir(parents=True, exist_ok=True)
                LEGACY_CHECKPOINT_FILE.replace(target)
        except (OSError, ValueError, json.JSONDecodeError):
            pass
    return target
