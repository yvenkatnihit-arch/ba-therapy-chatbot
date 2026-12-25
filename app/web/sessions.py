"""Server-side login sessions for the web UI (D59). The browser only holds a random token in an HttpOnly cookie.

Each login has its own app clock (the "App date" picker), so two people testing different dates never share one.
Sessions live in memory: a server restart logs everyone out, which is fine for a demo (documented limit).
"""
from __future__ import annotations

import secrets
import threading
import time
from dataclasses import dataclass, field

from app.clock import Clock

COOKIE = "ba_session"
IDLE_SECONDS = 12 * 3600


@dataclass
class WebSession:
    user_id: int
    username: str
    clock: Clock
    force_new: bool = False            # "New session" pressed: the next message starts a new chat
    confirmed_safe: bool = False       # "I'm safe right now" pressed: the next turn may lower safety mode
    last_seen: float = field(default_factory=time.time)


class UserLocks:
    """One lock per user: a person's turns (and their data deletion) never overlap; other people's do."""

    def __init__(self):
        self._items: dict[int, threading.Lock] = {}
        self._guard = threading.Lock()

    def of(self, user_id: int) -> threading.Lock:
        with self._guard:
            return self._items.setdefault(user_id, threading.Lock())


class SessionStore:
    def __init__(self, default_date: str | None = None):
        self._items: dict[str, WebSession] = {}
        self._lock = threading.Lock()
        self._default_date = default_date or None

    def create(self, user_id: int, username: str) -> str:
        token = secrets.token_urlsafe(32)
        with self._lock:
            self._items[token] = WebSession(user_id, username, Clock(self._default_date))
        return token

    def get(self, token: str | None) -> WebSession | None:
        if not token:
            return None
        with self._lock:
            ws = self._items.get(token)
            if ws is None:
                return None
            if time.time() - ws.last_seen > IDLE_SECONDS:
                del self._items[token]
                return None
            ws.last_seen = time.time()
            return ws

    def drop(self, token: str | None) -> None:
        with self._lock:
            self._items.pop(token or "", None)

    def drop_user(self, user_id: int) -> None:
        """After delete-my-data: every login of that user ends."""
        with self._lock:
            for t in [t for t, ws in self._items.items() if ws.user_id == user_id]:
                del self._items[t]
