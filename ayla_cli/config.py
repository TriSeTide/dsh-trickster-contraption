"""Runtime configuration.

Base URL precedence:
1. AYLA_BASE_URL environment variable
2. ~/.ayla-cli/config.json {"base_url": "..."}
3. http://127.0.0.1:8100
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

CONFIG_DIR = Path(os.environ.get("AYLA_CONFIG_DIR", str(Path.home() / ".ayla-cli")))
CONFIG_PATH = CONFIG_DIR / "config.json"
SESSION_PATH = CONFIG_DIR / "session.json"
CACHE_DIR = CONFIG_DIR / "cache"

DEFAULT_BASE_URL = "http://127.0.0.1:8100"
DEFAULT_WIDTH = int(os.environ.get("AYLA_WIDTH", "100"))
MAX_PAGE_IMAGES = int(os.environ.get("AYLA_MAX_PAGE_IMAGES", "4"))
IMAGE_MAX_BYTES = int(os.environ.get("AYLA_IMAGE_MAX_BYTES", str(2 * 1024 * 1024)))
IMAGE_MAX_DIM = int(os.environ.get("AYLA_IMAGE_MAX_DIM", "1024"))
PAGE_HISTORY_LIMIT = 20
PAGE_HISTORY_PAGE = 50


def normalize_base_url(value: str) -> str:
    """Validate and normalize an Ayla backend root URL.

    Accepts http(s) only. A trailing /api/v1 is allowed; AylaClient strips it
    to derive the root URL. Returns a URL without a trailing slash.
    """
    text = str(value or "").strip()
    if not text:
        raise ValueError("base URL 不能为空")
    if "://" not in text:
        text = "http://" + text
    parts = urlsplit(text)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise ValueError("base URL 必须是 http(s)://host[:port]")
    path = parts.path.rstrip("/")
    if path.endswith("/api/v1"):
        path = path[: -len("/api/v1")]
    normalized = urlunsplit((parts.scheme, parts.netloc, path, "", ""))
    return normalized.rstrip("/")


def load_config() -> dict:
    try:
        raw = CONFIG_PATH.read_text(encoding="utf-8")
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def save_config(data: dict) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(CONFIG_DIR, 0o700)
    except OSError:
        pass
    fd, tmp_name = tempfile.mkstemp(prefix="config-", suffix=".json", dir=CONFIG_DIR)
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, CONFIG_PATH)
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass


def get_base_url() -> str:
    env = os.environ.get("AYLA_BASE_URL")
    if env:
        return normalize_base_url(env)
    configured = load_config().get("base_url")
    if configured:
        try:
            return normalize_base_url(str(configured))
        except ValueError:
            pass
    return DEFAULT_BASE_URL


def set_base_url(value: str) -> str:
    normalized = normalize_base_url(value)
    data = load_config()
    data["base_url"] = normalized
    save_config(data)
    return normalized
