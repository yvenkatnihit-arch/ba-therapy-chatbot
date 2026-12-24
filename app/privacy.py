"""Privacy: export and delete a user's data (PLAN 4.4, G4).

Delete (D38): first the user's vectors in the Chroma store (a failure here raises before any SQL change, so the
user can simply retry), then ONE SQLite transaction: messages, facts, sessions, agent_runs, llm_calls, the user's embed_cache rows
(matched by message text_hash), then the user row, then an audit_log row WITHOUT content (HMAC user hash only).
`secure_delete` makes SQLite zero deleted cells; `wal_checkpoint(TRUNCATE)` removes old page images from the WAL.
Chroma keeps no message text (ids, vectors and user_id/role/date metadata only); its index files may keep deleted
vectors until its own compaction, which we cannot force: documented limit.
Known limit: embed_cache rows for LLM-derived query strings (kb/memory queries) have no link to a message and
are not matched; they hold a hash and a vector, not text.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import sqlite3
from datetime import datetime

from app import logs, vectorstore
from app.clock import Clock

_MSG_EXPORT_COLS = ("id,session_id,seq,role,content,rendered_json,created_at_app,route,safety_label,risk,"
                    "exclude_from_memory")


def user_hash(user_id: int, salt: str) -> str:
    """Same construction as logs.hash_id, so audit rows correlate with log lines when the salt matches."""
    return hmac.new(salt.encode() or b"dev", str(user_id).encode(), hashlib.sha256).hexdigest()[:12]


def export_user(conn: sqlite3.Connection, user_id: int) -> dict:
    """Everything stored about the user as plain JSON-serialisable data. No password hash, no embeddings."""
    u = conn.execute("SELECT id, username, country, risk_state, risk_updated_at, created_at FROM users WHERE id=?",
                     (user_id,)).fetchone()
    if u is None:
        return {}
    sessions = [dict(r) for r in conn.execute(
        "SELECT id, started_at, last_activity_at, ended_at, end_reason, summary, summary_status, rolling_summary "
        "FROM sessions "
        "WHERE user_id=? ORDER BY id", (user_id,))]
    messages = []
    for r in conn.execute(f"SELECT {_MSG_EXPORT_COLS} FROM messages WHERE user_id=? ORDER BY session_id, seq",
                          (user_id,)):
        d = dict(r)
        d["rendered"] = json.loads(d.pop("rendered_json")) if d["rendered_json"] else None
        d["exclude_from_memory"] = bool(d["exclude_from_memory"])
        messages.append(d)
    facts = [dict(r) for r in conn.execute(
        "SELECT id, fact_type, slot_key, value_text, status, event_date, numeric_value, reported_at, is_current, "
        "change_kind, supersedes_id, source_message_id, session_id, confidence FROM facts WHERE user_id=? ORDER BY id",
        (user_id,))]
    for f in facts:
        f["is_current"] = bool(f["is_current"])
    return {"user": dict(u), "sessions": sessions, "messages": messages, "facts": facts,
            "exported_at": datetime.now().isoformat(timespec="seconds")}


def delete_user_data(conn: sqlite3.Connection, user_id: int, clock: Clock, salt: str) -> dict:
    """Erase the user and everything derived from them. Returns row counts (no content)."""
    conn.commit()
    conn.execute("PRAGMA secure_delete=ON")
    counts: dict[str, int] = {}
    counts["vectors"] = vectorstore.store_for(conn).chat_delete_user(user_id)
    try:
        conn.execute("BEGIN IMMEDIATE")
        hashes = [r[0] for r in conn.execute("SELECT DISTINCT text_hash FROM messages WHERE user_id=? "
                                             "AND text_hash IS NOT NULL", (user_id,))]
        for i in range(0, len(hashes), 500):
            chunk = hashes[i:i + 500]
            conn.execute(f"DELETE FROM embed_cache WHERE text_hash IN ({','.join('?' * len(chunk))})", chunk)
        counts["embed_cache"] = len(hashes)
        conn.execute("UPDATE facts SET supersedes_id=NULL, source_message_id=NULL WHERE user_id=?", (user_id,))
        for table in ("facts", "messages", "sessions", "agent_runs", "llm_calls"):
            counts[table] = conn.execute(f"DELETE FROM {table} WHERE user_id=?", (user_id,)).rowcount
        counts["users"] = conn.execute("DELETE FROM users WHERE id=?", (user_id,)).rowcount
        conn.execute("INSERT INTO audit_log(ts,user_hash,action,detail) VALUES(?,?,?,?)",
                     (clock.now().isoformat(timespec="seconds"), user_hash(user_id, salt), "delete_user_data",
                      json.dumps(counts, sort_keys=True)))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    logs.event("user_data_deleted", user=logs.hash_id(user_id), **{f"n_{k}": v for k, v in counts.items()})
    return counts
