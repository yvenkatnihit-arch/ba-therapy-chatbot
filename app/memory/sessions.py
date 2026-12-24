"""Sessions and messages: write-through short-term memory, exact resume, history window (PLAN 4.3, 4.5).

- A new session starts after a gap >= SESSION_GAP_MINUTES on the APP clock, on a date change, or on request.
- The user message is written BEFORE the pipeline runs, keyed by client_turn_id (idempotent: a Streamlit rerun
  can never insert it twice, and a crash still leaves the message).
- The assistant row stores `rendered_json`: the exact segments/labels the user saw. Resume replays it and never
  regenerates a reply.
- Every query filters by user_id.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime

from app import logs, vectorstore
from app.clock import Clock
from app.config import Settings
from app.llm import normalise_text

from .txn import atomic

CRISIS_LABELS = ("crisis_self", "crisis_others", "abuse", "third_party")
PER_MESSAGE_TOKENS = 200
NOT_CRISIS_SQL = ("exclude_from_memory=0 AND COALESCE(safety_label,'') NOT IN ('crisis_self','crisis_others',"
                  "'abuse','third_party') AND COALESCE(route,'') NOT IN ('crisis_self','crisis_others','abuse',"
                  "'third_party')")


def estimate_tokens(text: str) -> int:
    return (len(text) + 3) // 4


def text_hash(text: str) -> str:
    """Same hash the embed cache uses (sha256 of whitespace-normalised text), so delete can purge cache rows."""
    return hashlib.sha256(normalise_text(text).encode()).hexdigest()


def is_crisis(label: str | None, route: str | None) -> bool:
    return (label in CRISIS_LABELS) or (route in CRISIS_LABELS)


def _iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


@dataclass
class SessionInfo:
    id: int
    is_new: bool
    prev_session_id: int | None
    prev_summary: str | None
    prev_summary_status: str | None = None


@dataclass
class ResumeState:
    session_id: int | None               # None: nothing to resume (no session, or the last one has ended)
    resumable: bool
    messages: list[dict] = field(default_factory=list)


# ---------------------------------------------------------------------------------- sessions
def _prev_session(conn: sqlite3.Connection, user_id: int, other_than: int | None) -> sqlite3.Row | None:
    """The CLOSED session with at least one message that was used most recently, other than `other_than`.
    Ordered by last activity, not id: after a continued old chat (D53), the chat the user just left is the
    "previous" one even though it was started later. Without continued chats both orders are the same."""
    q = ("SELECT s.* FROM sessions s WHERE s.user_id=? AND s.ended_at IS NOT NULL "
         "AND EXISTS(SELECT 1 FROM messages m WHERE m.session_id=s.id AND m.user_id=s.user_id)")
    args: list = [user_id]
    if other_than is not None:
        q += " AND s.id<>?"
        args.append(other_than)
    return conn.execute(q + " ORDER BY s.last_activity_at DESC, s.id DESC LIMIT 1", args).fetchone()


def _current(conn: sqlite3.Connection, user_id: int) -> sqlite3.Row | None:
    """The user's open session if there is one (at most one is open), else the newest. A continued old chat is
    open while having a smaller id than newer closed chats, so "newest id" alone is not enough (D53)."""
    return conn.execute("SELECT * FROM sessions WHERE user_id=? ORDER BY (ended_at IS NULL) DESC, id DESC LIMIT 1",
                        (user_id,)).fetchone()


def _info(conn, user_id: int, sid: int, is_new: bool) -> SessionInfo:
    prev = _prev_session(conn, user_id, sid)
    if prev is None:
        return SessionInfo(sid, is_new, None, None, None)
    done = prev["summary_status"] == "done" and bool(prev["summary"])
    return SessionInfo(sid, is_new, prev["id"], prev["summary"] if done else None, prev["summary_status"])


def _close(conn, user_id: int, row: sqlite3.Row, reason: str) -> None:
    has_msgs = conn.execute("SELECT 1 FROM messages WHERE session_id=? AND user_id=? LIMIT 1",
                            (row["id"], user_id)).fetchone()
    status = "pending" if has_msgs else "done"        # nothing to summarise in an empty session
    conn.execute("UPDATE sessions SET ended_at=?, end_reason=?, summary_status=? WHERE id=? AND user_id=?",
                 (row["last_activity_at"], reason, status, row["id"], user_id))


def ensure_session(conn: sqlite3.Connection, user_id: int, clock: Clock, settings: Settings,
                   force_new: bool = False) -> SessionInfo:
    """Return the open session or start a new one (closing the old one with summary_status='pending')."""
    now = clock.now()
    with atomic(conn):
        last = _current(conn, user_id)
        if last is not None and last["ended_at"] is None:
            last_act = datetime.fromisoformat(last["last_activity_at"])
            reason = None
            if force_new:
                reason = "button"
            elif last_act.date() != now.date():
                reason = "date_change"
            elif (now - last_act).total_seconds() >= settings.session_gap_minutes * 60:
                reason = "gap"
            if reason is None:
                return _info(conn, user_id, last["id"], False)
            _close(conn, user_id, last, reason)
            logs.event("session_closed", user=logs.hash_id(user_id), reason=reason)
        cur = conn.execute("INSERT INTO sessions(user_id,started_at,last_activity_at,summary_status) "
                           "VALUES(?,?,?,'open')", (user_id, _iso(now), _iso(now)))
        sid = cur.lastrowid
        info = _info(conn, user_id, sid, True)
    logs.event("session_started", user=logs.hash_id(user_id), session=logs.hash_id(sid),
               has_prev=info.prev_session_id is not None)
    return info


def close_session(conn: sqlite3.Connection, user_id: int, session_id: int, reason: str = "logout") -> None:
    """Explicit close (logout). The summary is produced lazily later."""
    with atomic(conn):
        row = conn.execute("SELECT * FROM sessions WHERE id=? AND user_id=? AND ended_at IS NULL",
                           (session_id, user_id)).fetchone()
        if row is not None:
            _close(conn, user_id, row, reason)


def reopen_session(conn: sqlite3.Connection, user_id: int, session_id: int, clock: Clock) -> bool:
    """Continue an old chat (D53). The chat becomes the open one again: the open chat (if another) is closed with
    reason 'switched' (its summary is made lazily, as for any close), and the old chat's activity time moves to now
    so the gap and date rules count from the moment the user picked it. Its stored summary is out of date from
    here on, so its status goes back to 'open' and the end-of-chat summary is made again when it closes (it builds
    on the rolling note, D51). Messages, facts, vectors and dates already saved are not touched.
    Returns False when the chat is not this user's or has no messages."""
    now = _iso(clock.now())
    with atomic(conn):
        row = conn.execute("SELECT s.* FROM sessions s WHERE s.id=? AND s.user_id=? AND EXISTS(SELECT 1 FROM "
                           "messages m WHERE m.session_id=s.id AND m.user_id=s.user_id)", (session_id, user_id)
                           ).fetchone()
        if row is None:
            return False
        for o in conn.execute("SELECT * FROM sessions WHERE user_id=? AND ended_at IS NULL AND id<>?",
                              (user_id, session_id)).fetchall():
            _close(conn, user_id, o, "switched")
        conn.execute("UPDATE sessions SET ended_at=NULL, end_reason=NULL, summary_status='open', last_activity_at=? "
                     "WHERE id=? AND user_id=?", (now, session_id, user_id))
    logs.event("session_reopened", user=logs.hash_id(user_id), session=logs.hash_id(session_id),
               was_closed=row["ended_at"] is not None)
    return True


# ---------------------------------------------------------------------------------- messages
def find_message_by_turn(conn, user_id: int, client_turn_id: str, role: str = "user") -> int | None:
    r = conn.execute("SELECT id FROM messages WHERE user_id=? AND client_turn_id=? AND role=?",
                     (user_id, client_turn_id, role)).fetchone()
    return r["id"] if r else None


def _save(conn, session_id: int, user_id: int, role: str, text: str, client_turn_id: str | None, clock: Clock, *,
          rendered_json=None, route=None, safety_label=None, risk=None, prompt_version=None, run_id=None,
          embedding=None, embed_model=None, exclude_from_memory: bool = False) -> int | None:
    now = clock.now()
    with atomic(conn):
        sess = conn.execute("SELECT id, last_activity_at FROM sessions WHERE id=? AND user_id=?",
                            (session_id, user_id)).fetchone()
        if sess is None:
            raise ValueError("unknown session for this user")
        if client_turn_id and find_message_by_turn(conn, user_id, client_turn_id, role) is not None:
            return None
        last = conn.execute("SELECT COALESCE(MAX(seq),0) AS s, MAX(created_at_app) AS t FROM messages "
                            "WHERE session_id=?", (session_id,)).fetchone()
        stamp = max([now, datetime.fromisoformat(sess["last_activity_at"])]
                    + ([datetime.fromisoformat(last["t"])] if last["t"] else []))   # monotonic per session
        if rendered_json is not None and not isinstance(rendered_json, str):
            rendered_json = json.dumps(rendered_json, ensure_ascii=False)
        excl = int(exclude_from_memory or is_crisis(safety_label, route))
        cur = conn.execute(
            "INSERT INTO messages(session_id,user_id,seq,client_turn_id,role,content,rendered_json,created_at_app,"
            "created_at_wall,route,safety_label,risk,prompt_version,run_id,embed_model,text_hash,"
            "exclude_from_memory) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (session_id, user_id, last["s"] + 1, client_turn_id, role, text, rendered_json, _iso(stamp),
             _iso(datetime.now()), route, safety_label, risk, prompt_version, run_id,
             embed_model if embedding is not None else None, text_hash(text), excl))
        conn.execute("UPDATE sessions SET last_activity_at=? WHERE id=? AND user_id=?",
                     (_iso(stamp), session_id, user_id))
        mid = cur.lastrowid
    if embedding is not None and not excl:         # vector store second: a failure leaves the message unsearchable only
        _put_vector(conn, mid, user_id, role, embedding, _iso(stamp))
    return mid


def _put_vector(conn, message_id: int, user_id: int, role: str, vec, created_at: str) -> None:
    try:
        vectorstore.store_for(conn).chat_upsert(message_id, user_id, vec, created_at, role)
    except Exception as e:  # noqa: BLE001  (the SQLite row is already saved; reconcile_chat can re-add the vector)
        logs.event("vector_write_failed", level="WARNING", error_type=type(e).__name__)


def save_user_message(conn, session_id: int, user_id: int, text: str, client_turn_id: str | None, clock: Clock, *,
                      embedding=None, embed_model: str | None = None, exclude_from_memory: bool = False) -> int | None:
    """Write the user's message BEFORE the pipeline runs. Returns the new id, or None for a duplicate turn."""
    return _save(conn, session_id, user_id, "user", text, client_turn_id, clock, embedding=embedding,
                 embed_model=embed_model, exclude_from_memory=exclude_from_memory)


def save_assistant_message(conn, session_id: int, user_id: int, text: str, clock: Clock, *, rendered_json=None,
                           route: str | None = None, safety_label: str | None = None, risk: str | None = None,
                           prompt_version: str | None = None, run_id: str | None = None,
                           client_turn_id: str | None = None, embedding=None,
                           embed_model: str | None = None) -> int | None:
    """Write the assistant row with the exact rendered segments the user saw (dict/list or JSON string)."""
    return _save(conn, session_id, user_id, "assistant", text, client_turn_id, clock, rendered_json=rendered_json,
                 route=route, safety_label=safety_label, risk=risk, prompt_version=prompt_version, run_id=run_id,
                 embedding=embedding, embed_model=embed_model)


def mark_message_safety(conn, user_id: int, message_id: int, *, safety_label: str | None = None,
                        route: str | None = None, risk: str | None = None) -> None:
    """Record the safety decision on an already-saved user message; crisis messages leave memory."""
    excl = int(is_crisis(safety_label, route))
    with atomic(conn):
        conn.execute("UPDATE messages SET safety_label=COALESCE(?,safety_label), route=COALESCE(?,route), "
                     "risk=COALESCE(?,risk), exclude_from_memory=MAX(exclude_from_memory,?) "
                     "WHERE id=? AND user_id=?", (safety_label, route, risk, excl, message_id, user_id))
    if excl:                                        # a crisis message leaves memory: drop its vector too
        try:
            vectorstore.store_for(conn).chat_delete([message_id])
        except Exception as e:  # noqa: BLE001
            logs.event("vector_delete_failed", level="WARNING", error_type=type(e).__name__)


def attach_embedding(conn, message_id: int, vec, model: str, *, user_id: int | None = None) -> None:
    """Store the message vector after the fact (embedding runs in parallel with the analyzer)."""
    q, args = "SELECT user_id, role, created_at_app, exclude_from_memory FROM messages WHERE id=?", [message_id]
    if user_id is not None:
        q += " AND user_id=?"
        args.append(user_id)
    row = conn.execute(q, args).fetchone()
    if row is None:
        return
    with atomic(conn):
        conn.execute("UPDATE messages SET embed_model=? WHERE id=?", (model, message_id))
    if not row["exclude_from_memory"]:
        _put_vector(conn, message_id, row["user_id"], row["role"], vec, row["created_at_app"])


# ---------------------------------------------------------------------------------- history window
def clip_text(text: str, max_tokens: int = PER_MESSAGE_TOKENS) -> tuple[str, bool]:
    """Keep head and tail of an over-long message (tokens = chars/4)."""
    limit = max_tokens * 4
    if len(text) <= limit:
        return text, False
    mark = " … "
    head = (limit - len(mark)) // 2
    return text[:head] + mark + text[len(text) - (limit - len(mark) - head):], True


def recent_messages(conn, session_id: int, n: int = 6, max_tokens: int = 900, *, user_id: int | None = None,
                    exclude_ids: set[int] | None = None, per_message_tokens: int = PER_MESSAGE_TOKENS) -> list[dict]:
    """Last `n` messages (chronological), each <= per_message_tokens, total <= max_tokens (oldest dropped first)."""
    q = "SELECT id, role, content, created_at_app, seq FROM messages WHERE session_id=?"
    args: list = [session_id]
    if user_id is not None:
        q += " AND user_id=?"
        args.append(user_id)
    rows = conn.execute(q + " ORDER BY seq DESC", args).fetchall()
    skip = exclude_ids or set()
    picked = [r for r in rows if r["id"] not in skip][:n][::-1]
    out, clipped = [], 0
    for r in picked:
        txt, was = clip_text(r["content"], per_message_tokens)
        clipped += was
        out.append({"id": r["id"], "seq": r["seq"], "role": r["role"], "content": txt, "created_at": r["created_at_app"],
                    "truncated": was})
    dropped = 0
    while len(out) > 1 and sum(estimate_tokens(m["content"]) for m in out) > max_tokens:
        out.pop(0)
        dropped += 1
    if out and estimate_tokens(out[0]["content"]) > max_tokens:
        out[0]["content"], _ = clip_text(out[0]["content"], max_tokens)
        out[0]["truncated"] = True
    if clipped or dropped:
        logs.event("history_truncated", clipped=clipped, dropped=dropped)
    return out


# ---------------------------------------------------------------------------------- resume
def load_session_for_resume(conn, user_id: int, clock: Clock, settings: Settings) -> ResumeState:
    """Rebuild the open session's chat from rows (ORDER BY seq) using the stored rendered_json. Never regenerates.

    If the last session has gap/date-expired, nothing is resumable: the next message goes through ensure_session,
    which closes it and starts a new one.
    """
    now = clock.now()
    last = _current(conn, user_id)
    if last is None or last["ended_at"] is not None:
        return ResumeState(None, False)
    last_act = datetime.fromisoformat(last["last_activity_at"])
    if last_act.date() != now.date() or (now - last_act).total_seconds() >= settings.session_gap_minutes * 60:
        return ResumeState(None, False)
    rows = conn.execute("SELECT id, seq, role, content, rendered_json, created_at_app, route, safety_label "
                        "FROM messages WHERE session_id=? AND user_id=? ORDER BY seq", (last["id"], user_id)).fetchall()
    msgs = [{"id": r["id"], "seq": r["seq"], "role": r["role"], "text": r["content"],
             "rendered": json.loads(r["rendered_json"]) if r["rendered_json"] else None,
             "created_at": r["created_at_app"], "route": r["route"], "safety_label": r["safety_label"]}
            for r in rows]
    return ResumeState(last["id"], True, msgs)


# ---------------------------------------------------------------------------------- summaries (see summary.py)
def summarise_session(conn, llm, session_id: int, **kw) -> str:
    from .summary import summarise_session as _impl
    return _impl(conn, llm, session_id, **kw)


def extractive_summary(conn, session_id: int) -> str:
    from .summary import extractive_summary as _impl
    return _impl(conn, session_id)


def previous_context(conn, user_id: int, session_id: int, today):
    from .summary import previous_context as _impl
    return _impl(conn, user_id, session_id, today)


# ---------------------------------------------------------------------------------- past chats (D50)
TITLE_CHARS = 48
CRISIS_TITLE = "Safety conversation"


@dataclass
class ChatListItem:
    session_id: int
    started_at: datetime
    last_activity_at: datetime
    n_messages: int
    title: str
    is_open: bool


def _title(first_user_text: str | None, only_crisis: bool) -> str:
    """Code-made title (never an LLM): the first non-crisis user message, cut at a word."""
    if only_crisis or not first_user_text:
        return CRISIS_TITLE if only_crisis else "(empty chat)"
    t = " ".join(first_user_text.split())
    return t if len(t) <= TITLE_CHARS else t[:TITLE_CHARS].rsplit(" ", 1)[0] + "..."


def list_chats(conn: sqlite3.Connection, user_id: int, limit: int = 30, *,
               current_session_id: int | None = None) -> list[ChatListItem]:
    """This user's chats with at least one message, most recently used first (a continued chat moves to the
    top, D53). Ownership: every query filters by user_id.
    `is_open` marks only `current_session_id` (the chat the next message goes to, from load_session_for_resume):
    an old chat nobody closed is not "current" once the gap or the date has passed."""
    rows = conn.execute(
        "SELECT s.id, s.started_at, s.last_activity_at, s.ended_at, COUNT(m.id) AS n FROM sessions s "
        "JOIN messages m ON m.session_id=s.id AND m.user_id=s.user_id WHERE s.user_id=? "
        "GROUP BY s.id ORDER BY s.last_activity_at DESC, (s.ended_at IS NULL) DESC, s.id DESC LIMIT ?",
        (user_id, limit)).fetchall()
    out = []
    for r in rows:
        first = conn.execute(f"SELECT content FROM messages WHERE session_id=? AND user_id=? AND role='user' AND "
                             f"{NOT_CRISIS_SQL} ORDER BY seq LIMIT 1", (r["id"], user_id)).fetchone()
        any_user = conn.execute("SELECT 1 FROM messages WHERE session_id=? AND user_id=? AND role='user' LIMIT 1",
                                (r["id"], user_id)).fetchone()
        out.append(ChatListItem(r["id"], datetime.fromisoformat(r["started_at"]),
                                datetime.fromisoformat(r["last_activity_at"]), int(r["n"]),
                                _title(first["content"] if first else None, bool(any_user) and first is None),
                                r["id"] == current_session_id))
    return out


def chat_messages(conn: sqlite3.Connection, user_id: int, session_id: int) -> list[dict]:
    """One chat exactly as it was shown (stored rendered segments, never regenerated). Empty list if the chat is
    not this user's."""
    rows = conn.execute("SELECT id, seq, role, content, rendered_json, created_at_app, route FROM messages "
                        "WHERE session_id=? AND user_id=? ORDER BY seq", (session_id, user_id)).fetchall()
    return [{"id": r["id"], "role": r["role"], "text": r["content"],
             "rendered": json.loads(r["rendered_json"]) if r["rendered_json"] else None,
             "created_at": r["created_at_app"], "route": r["route"]} for r in rows]
