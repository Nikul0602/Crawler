"""Small encrypted secret store backed by CRAWLMASTER_SECRET_KEY."""

import base64
import hashlib
import os
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken


def _fernet() -> Fernet | None:
    secret = os.getenv("CRAWLMASTER_SECRET_KEY", "").strip()
    if not secret:
        return None
    try:
        key = secret.encode()
        if len(key) != 44:
            key = base64.urlsafe_b64encode(hashlib.sha256(key).digest())
        return Fernet(key)
    except (ValueError, TypeError):
        return None


def read_secret(path: Path) -> str:
    fernet = _fernet()
    if fernet is None or not path.exists():
        return ""
    try:
        return fernet.decrypt(path.read_bytes()).decode()
    except (InvalidToken, OSError, UnicodeDecodeError):
        return ""


def write_secret(path: Path, value: str) -> bool:
    fernet = _fernet()
    if fernet is None:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(fernet.encrypt(value.encode()))
    return True
