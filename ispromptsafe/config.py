"""Where the chosen backend and key live: ~/.config/ispromptsafe/config.json (mode 600).

Environment variables win over the file: ISPROMPTSAFE_BACKEND (api | openrouter | typesafe),
OPENROUTER_API_KEY, TYPESAFE_API_KEY, ISPROMPTSAFE_API (endpoint of the free API).
"""

from __future__ import annotations

import json
import os
from pathlib import Path

BACKENDS = ("api", "openrouter", "typesafe")
DEFAULT_API = "https://ispromptsafe.com/api/check"


def config_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return Path(base) / "ispromptsafe" / "config.json"


def load() -> dict:
    try:
        return json.loads(config_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save(cfg: dict) -> Path:
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return path


def resolve(args_backend: str | None = None, args_key: str | None = None) -> dict:
    """Merge command line, environment and config file into one settings dict."""
    cfg = load()
    backend = args_backend or os.environ.get("ISPROMPTSAFE_BACKEND") or cfg.get("backend") or "api"
    if backend not in BACKENDS:
        raise ValueError(f"unknown backend {backend!r}; use one of {', '.join(BACKENDS)}")
    key = args_key
    if not key:
        if backend == "openrouter":
            key = os.environ.get("OPENROUTER_API_KEY") or cfg.get("openrouter_key")
        elif backend == "typesafe":
            key = os.environ.get("TYPESAFE_API_KEY") or cfg.get("typesafe_key")
    return {
        "backend": backend,
        "key": key,
        "api": os.environ.get("ISPROMPTSAFE_API") or cfg.get("api") or DEFAULT_API,
        "configured": bool(cfg),
    }
