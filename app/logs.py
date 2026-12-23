"""PII-free structured JSON logs (PLAN 8). Never log message text, facts or names."""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
import sys
import time

_SALT = ""
_LOG_CONTENT = False
_SECRET_RE = re.compile(r"AIza[0-9A-Za-z_\-]{20,}")


def configure(level: str = "INFO", salt: str = "", log_content: bool = False) -> None:
    global _SALT, _LOG_CONTENT
    _SALT, _LOG_CONTENT = salt, log_content
    root = logging.getLogger("ba")
    root.handlers.clear()
    h = logging.StreamHandler(sys.stdout)
    h.setFormatter(logging.Formatter("%(message)s"))
    root.addHandler(h)
    root.setLevel(level.upper())
    root.propagate = False


def hash_id(value: object) -> str:
    """HMAC of an id so logs can correlate without exposing it."""
    return hmac.new(_SALT.encode() or b"dev", str(value).encode(), hashlib.sha256).hexdigest()[:12]


def redact_exc(exc: BaseException) -> str:
    """Exception class only. Messages from SDKs/pydantic can embed user input."""
    return type(exc).__name__


def scrub(text: str) -> str:
    return _SECRET_RE.sub("[KEY]", text)


def event(event_name: str, level: str = "INFO", **fields: object) -> None:
    """One JSON line. Fields named text/content/message are dropped unless LOG_CONTENT=1."""
    rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "level": level, "event": event_name}
    for k, v in fields.items():
        if k in {"text", "content", "message", "facts", "name"} and not _LOG_CONTENT:
            continue
        rec[k] = scrub(v) if isinstance(v, str) else v
    logging.getLogger("ba").log(getattr(logging, level.upper(), logging.INFO),
                                json.dumps(rec, ensure_ascii=False, default=str))
