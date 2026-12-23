"""Chat-memory RAG (PLAN 4.2): which of THIS user's past messages relate to the new one?

- User-role messages only; crisis / exclude_from_memory rows never come back; every query filters by user_id.
- score = 0.8 * cosine (max over the query vectors) + 0.2 * exp(-delta_days / 14).
- Only messages already in the prompt's 6-message window are excluded; older messages of the same session
  stay retrievable (that is how in-session context beyond 6 messages comes back).
- Messages of the session that created a due plan (facts.source_message_id) are candidates flagged
  `linked_to_due_plan`, and the best of them is guaranteed a slot, so the "tired" message that led to the plan is
  considered when the bot asks how the plan went.
- `time_range` (inclusive dates, from the analyzer's time_ref) is a hard filter.
"""
from __future__ import annotations

import math
import sqlite3
from datetime import date, datetime

import numpy as np

from app.db import blob_to_vec
from app.memory.dates import relative_phrase, short_date
from app.memory.sessions import NOT_CRISIS_SQL
from app.types import ChatHit

W_COSINE, W_RECENCY, HALF_LIFE_DAYS = 0.8, 0.2, 14.0


def _unit(v: np.ndarray) -> np.ndarray:
    v = np.asarray(v, dtype=np.float32).ravel()
    n = float(np.linalg.norm(v))
    return v / n if n else v


def recency(msg_date: date, today: date) -> float:
    return math.exp(-max(0, (today - msg_date).days) / HALF_LIFE_DAYS)


def search_chat(conn: sqlite3.Connection, user_id: int, query_vecs: list[np.ndarray], today: date, *,
                exclude_message_ids: set[int] | None = None, due_plan_source_ids: list[int] | None = None,
                time_range: tuple[date, date] | None = None, k: int = 3) -> list[ChatHit]:
    exclude = exclude_message_ids or set()
    if query_vecs is not None and np.ndim(query_vecs) == 1 and len(query_vecs):
        query_vecs = [query_vecs]                      # a single vector is accepted too
    qs = [_unit(q) for q in (query_vecs if query_vecs is not None else [])]

    linked_sessions: set[int] = set()
    if due_plan_source_ids:
        marks = ",".join("?" * len(due_plan_source_ids))
        linked_sessions = {r["session_id"] for r in conn.execute(
            f"SELECT session_id FROM messages WHERE user_id=? AND id IN ({marks})",
            [user_id, *due_plan_source_ids])}
    source_ids = set(due_plan_source_ids or [])

    rows = conn.execute(
        "SELECT id, session_id, content, created_at_app, embedding FROM messages "
        f"WHERE user_id=? AND role='user' AND {NOT_CRISIS_SQL}", (user_id,)).fetchall()

    scored: list[tuple[float, int, ChatHit]] = []
    for r in rows:
        if r["id"] in exclude:
            continue
        created = datetime.fromisoformat(r["created_at_app"])
        if time_range and not (time_range[0] <= created.date() <= time_range[1]):
            continue
        linked = r["session_id"] in linked_sessions or r["id"] in source_ids
        cos = 0.0
        if r["embedding"] is not None and qs:
            v = _unit(blob_to_vec(r["embedding"]))
            if v.shape == qs[0].shape:
                cos = max(float(q @ v) for q in qs)
        elif not linked:
            continue                                   # un-embedded rows are only candidates via a plan link
        score = W_COSINE * cos + W_RECENCY * recency(created.date(), today)
        scored.append((score, r["id"], ChatHit(message_id=r["id"], created_at=created, text=r["content"],
                                               score=score, linked_to_due_plan=linked)))
    scored.sort(key=lambda t: (-t[0], -t[1]))
    top = [h for _, _, h in scored[:k]]
    if k > 0 and linked_sessions and not any(h.linked_to_due_plan for h in top):
        best_linked = next((h for _, _, h in scored if h.linked_to_due_plan), None)
        if best_linked is not None:
            top = top[:k - 1] + [best_linked]          # guaranteed slot for the plan-linked message
    return top


def chat_label(hit: ChatHit, today: date | None = None) -> str:
    """'[Chat, 10 Dec]' (year added only when it is not the current year)."""
    d = hit.created_at.date()
    with_year = today is not None and d.year != today.year
    return f"[Chat, {short_date(d, with_year=with_year)}]"


def chat_when(hit: ChatHit, today: date) -> str:
    """The calendar-rule phrase the reply may use ('last week', 'on Thu 10 Dec')."""
    return relative_phrase(hit.created_at.date(), today)
