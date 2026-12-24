"""Chat-memory RAG (PLAN 4.2): which of THIS user's past messages relate to the new one?

- Vectors live in Chroma (`app/vectorstore.py`); text, dates and the crisis flag live in SQLite (D38).
- User-role messages by default; crisis / exclude_from_memory rows never come back; every query filters by user_id.
- `role="assistant"` searches the coach's own earlier COACHING replies (never templates or refusals), only when the
  user asks what the coach suggested (`asks_about_my_replies`, D47). Their text is rebuilt from the stored segments
  without code-added lines or labels, and the composer sees them marked as the coach's words.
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
import re
import sqlite3
from datetime import date, datetime

import numpy as np

from app import logs, vectorstore
from app.generation.render import coach_words
from app.memory.dates import relative_phrase, short_date
from app.memory.sessions import NOT_CRISIS_SQL
from app.types import ChatHit

W_COSINE, W_RECENCY, HALF_LIFE_DAYS = 0.8, 0.2, 14.0
MAX_CANDIDATES = 2000        # vectors fetched per query vector; far above any demo user's history


def _unit(v: np.ndarray) -> np.ndarray:
    v = np.asarray(v, dtype=np.float32).ravel()
    n = float(np.linalg.norm(v))
    return v / n if n else v


# The user asks what the COACH said or suggested earlier (not what the user said).
_ASKS_MY_REPLIES = re.compile(
    r"\b(?:you|u)\s+(?:suggested|said|told|recommended|advised|proposed|gave|came up with|mentioned)\b"
    r"|\bdid\s+(?:you|u)\s+(?:suggest|say|tell|recommend|advise|propose|give|mention)\b"
    r"|\b(?:your|ur)\s+(?:suggestion|advice|idea|tip|recommendation)s?\b"
    r"|\bwhat\s+did\s+we\s+(?:talk|discuss|say|plan|agree|decide)\w*", re.I)


def asks_about_my_replies(text: str) -> bool:
    return bool(_ASKS_MY_REPLIES.search(text or ""))


def recency(msg_date: date, today: date) -> float:
    return math.exp(-max(0, (today - msg_date).days) / HALF_LIFE_DAYS)


def search_chat(conn: sqlite3.Connection, user_id: int, query_vecs: list[np.ndarray], today: date, *,
                exclude_message_ids: set[int] | None = None, due_plan_source_ids: list[int] | None = None,
                time_range: tuple[date, date] | None = None, k: int = 3, role: str = "user") -> list[ChatHit]:
    if role not in ("user", "assistant"):
        raise ValueError(f"unknown role {role!r}")
    exclude = exclude_message_ids or set()
    if role == "assistant":
        due_plan_source_ids = None                     # plan links are about what the user said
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

    # cosine per message from the vector store (this user's user-role vectors only); SQLite holds the text and dates
    cos_by_id: dict[int, float] = {}
    if qs:
        store = vectorstore.store_for(conn)
        try:
            for q in qs:
                for mid, c in store.chat_query(user_id, q, MAX_CANDIDATES, role=role):
                    cos_by_id[mid] = max(c, cos_by_id.get(mid, -1.0))
        except Exception as e:  # noqa: BLE001  (e.g. a vector of the wrong size): fall back to plan links only
            logs.event("chat_vector_query_failed", level="WARNING", error_type=type(e).__name__)
            cos_by_id = {}
    rows = conn.execute(
        "SELECT id, session_id, content, rendered_json, created_at_app FROM messages "
        f"WHERE user_id=? AND role=? AND {NOT_CRISIS_SQL}"
        + (" AND route='coaching'" if role == "assistant" else ""), (user_id, role)).fetchall()

    scored: list[tuple[float, int, ChatHit]] = []
    for r in rows:
        if r["id"] in exclude:
            continue
        created = datetime.fromisoformat(r["created_at_app"])
        if time_range and not (time_range[0] <= created.date() <= time_range[1]):
            continue
        linked = r["session_id"] in linked_sessions or r["id"] in source_ids
        cos = cos_by_id.get(r["id"], 0.0)
        if r["id"] not in cos_by_id and not linked:
            continue                                   # rows without a vector are only candidates via a plan link
        score = W_COSINE * cos + W_RECENCY * recency(created.date(), today)
        text = r["content"] if role == "user" else coach_words(r["rendered_json"], r["content"])
        if not text:
            continue
        scored.append((score, r["id"], ChatHit(message_id=r["id"], created_at=created, text=text,
                                               score=score, linked_to_due_plan=linked, role=role)))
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
