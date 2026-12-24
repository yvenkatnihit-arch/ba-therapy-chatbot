"""Username + password auth (PLAN 4.4). argon2id hashes; no plaintext, no hashes in logs or exports."""
from __future__ import annotations

import re
import sqlite3
from datetime import datetime

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from . import logs

_ph = PasswordHasher()                       # argon2id by default
_DUMMY_HASH = _ph.hash("not-a-real-password")   # equalises timing for unknown usernames
_USERNAME_RE = re.compile(r"^[a-z0-9_.-]{3,32}$")
MIN_PASSWORD_LEN = 8


class AuthError(ValueError):
    """Raised for invalid sign-up input (message is safe to show the user)."""


def normalise_username(username: str) -> str:
    return (username or "").strip().lower()


def _country(country: str | None) -> str:
    """Two-letter code, or OTHER (the generic contact list). "OTHER" used to be cut to "OT"."""
    c = (country or "IN").strip().upper()
    return c if c == "OTHER" else (c[:2] or "IN")


def create_user(conn: sqlite3.Connection, username: str, password: str, country: str = "IN", *,
                now: datetime | None = None) -> int:
    """Create a user and return the id. Usernames are case-insensitive. Raises AuthError on bad input/duplicate."""
    name = normalise_username(username)
    if not _USERNAME_RE.match(name):
        raise AuthError("Username must be 3-32 characters: letters, digits, '_', '.' or '-'.")
    if len(password or "") < MIN_PASSWORD_LEN:
        raise AuthError(f"Password must be at least {MIN_PASSWORD_LEN} characters.")
    country = _country(country)
    stamp = (now or datetime.now()).isoformat(timespec="seconds")
    try:
        cur = conn.execute("INSERT INTO users(username,password_hash,country,created_at) VALUES(?,?,?,?)",
                           (name, _ph.hash(password), country, stamp))
        conn.commit()
    except sqlite3.IntegrityError:
        conn.rollback()
        raise AuthError("That username is taken.") from None
    logs.event("user_created", user=logs.hash_id(cur.lastrowid))
    return cur.lastrowid


def verify(conn: sqlite3.Connection, username: str, password: str) -> int | None:
    """Return the user id when the credentials are right, else None."""
    row = conn.execute("SELECT id, password_hash FROM users WHERE username=?",
                       (normalise_username(username),)).fetchone()
    stored = row["password_hash"] if row else _DUMMY_HASH
    try:
        ok = _ph.verify(stored, password or "")
    except (VerificationError, InvalidHashError):
        ok = False
    if not ok or row is None:
        logs.event("login_failed", level="WARNING")
        return None
    if _ph.check_needs_rehash(stored):
        conn.execute("UPDATE users SET password_hash=? WHERE id=?", (_ph.hash(password), row["id"]))
        conn.commit()
    logs.event("login_ok", user=logs.hash_id(row["id"]))
    return row["id"]


def get_user(conn: sqlite3.Connection, user_id: int) -> dict | None:
    """Public profile (never the password hash)."""
    r = conn.execute("SELECT id, username, country, risk_state, risk_updated_at, created_at FROM users WHERE id=?",
                     (user_id,)).fetchone()
    return dict(r) if r else None


def set_country(conn: sqlite3.Connection, user_id: int, country: str) -> None:
    conn.execute("UPDATE users SET country=? WHERE id=?", (_country(country), user_id))
    conn.commit()
