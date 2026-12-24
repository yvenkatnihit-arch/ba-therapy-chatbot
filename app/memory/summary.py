"""Lazy session summaries (PLAN 4.3, U11). One small-model call per finished session, allowed to fail.

- Crisis turns are excluded; if the whole session was crisis -> summary_status='skipped_crisis'.
- A summary is NEVER a fact source: this module only writes sessions.summary, never the facts table.
- Baseline (control): `extractive_summary` is code only (last user message + the session's fact changes).
- On failure `previous_context` falls back to the previous session's last 4 messages (no extra call).
"""
from __future__ import annotations

import hashlib
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import date, datetime
from functools import lru_cache

import yaml
from jinja2 import StrictUndefined, Template

from app import logs
from app.config import ROOT
from app.llm import LLM
from app.types import FactRow

from . import facts as facts_mod
from .sessions import NOT_CRISIS_SQL, PER_MESSAGE_TOKENS, _prev_session, clip_text
from .txn import atomic

SUMMARY_MAX_TOKENS = 150
FALLBACK_MESSAGES = 4


@lru_cache(maxsize=1)
def load_summary_prompt() -> dict:
    """Parse prompts/summary.md: front-matter + body. prompt_version = 'summary@<version>+<sha8 of body>'."""
    raw = (ROOT / "prompts" / "summary.md").read_text(encoding="utf-8")
    m = re.match(r"---\n(.*?)\n---\n(.*)", raw, re.S)
    meta = yaml.safe_load(m[1]) if m else {}
    body = (m[2] if m else raw).strip()
    text = Template(body, undefined=StrictUndefined).render()
    return {"meta": meta, "system": text,
            "version": f"summary@{meta.get('version', 1)}+{hashlib.sha256(text.encode()).hexdigest()[:8]}"}


def _session(conn, session_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM sessions WHERE id=?", (session_id,)).fetchone()


def _messages(conn, user_id: int, session_id: int, *, only_clean: bool) -> list[sqlite3.Row]:
    q = ("SELECT id, role, content, created_at_app FROM messages WHERE session_id=? AND user_id=?"
         + (f" AND {NOT_CRISIS_SQL}" if only_clean else "") + " ORDER BY seq")
    return conn.execute(q, (session_id, user_id)).fetchall()


def _cap(text: str, max_tokens: int = SUMMARY_MAX_TOKENS) -> str:
    text = " ".join(text.split())
    limit = max_tokens * 4
    if len(text) <= limit:
        return text
    cut = text[:limit]
    end = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
    return cut[:end + 1] if end > limit // 2 else cut.rsplit(" ", 1)[0] + "..."


# ---------------------------------------------------------------------------------- baseline
def extractive_summary(conn: sqlite3.Connection, session_id: int) -> str:
    """Code-only baseline: the last user message plus the fact changes noted in that session."""
    s = _session(conn, session_id)
    if s is None:
        return ""
    uid = s["user_id"]
    users = [m for m in _messages(conn, uid, session_id, only_clean=True) if m["role"] == "user"]
    parts = []
    if users:
        parts.append("Last thing the user said: " + clip_text(users[-1]["content"], 40)[0])
    rows = conn.execute(
        "SELECT id FROM facts WHERE user_id=? AND session_id=? AND change_kind IN "
        "('new','update','correction','status_change','retraction') ORDER BY id", (uid, session_id)).fetchall()
    lines = []
    for r in rows[:4]:
        f = facts_mod.get_fact(conn, uid, r["id"])
        if f:
            lines.append(facts_mod.fact_label_line(f, f.reported_at.date()))
    if lines:
        parts.append("Noted: " + "; ".join(lines) + ".")
    return _cap(" ".join(parts))


# ---------------------------------------------------------------------------------- LLM summary
def _transcript(msgs: list[sqlite3.Row], max_chars: int) -> str:
    lines = []
    for m in msgs:
        who = "User" if m["role"] == "user" else "Assistant"
        lines.append(f"{who}: {clip_text(m['content'], 100 if m['role'] == 'user' else 50)[0]}")
    while len(lines) > 1 and sum(len(x) + 1 for x in lines) > max_chars:
        lines.pop(0)                          # keep the most recent turns
    return "\n".join(lines)


def summarise_session(conn: sqlite3.Connection, llm: LLM, session_id: int, *, mode: str = "llm",
                      retry_failed: bool = False, run_id: str | None = None) -> str:
    """Summarise a CLOSED session once. Returns the resulting summary_status. Never raises on LLM failure."""
    s = _session(conn, session_id)
    if s is None:
        return "missing"
    uid, status = s["user_id"], s["summary_status"]
    if status in {"done", "skipped_crisis", "open"} or (status == "failed" and not retry_failed):
        return status                                          # idempotent: no second call
    all_msgs = _messages(conn, uid, session_id, only_clean=False)
    msgs = _messages(conn, uid, session_id, only_clean=True)
    upto = max((m["id"] for m in msgs), default=None)
    if all_msgs and not msgs:
        return _store(conn, uid, session_id, None, "skipped_crisis", None, None, None)
    if not msgs:
        return _store(conn, uid, session_id, None, "done", None, None, None)
    if mode == "extractive":
        return _store(conn, uid, session_id, extractive_summary(conn, session_id), "done", "extractive", "extractive@1", upto)
    prompt = load_summary_prompt()
    note = s["rolling_summary"] if "rolling_summary" in s.keys() else None
    folded = s["rolling_upto_seq"] if note and "rolling_upto_seq" in s.keys() else 0
    if note:            # a long chat: the note already covers the start, the transcript covers the rest (D51)
        seqs = {r["id"]: r["seq"] for r in conn.execute("SELECT id, seq FROM messages WHERE session_id=?",
                                                         (session_id,))}
        msgs = [m for m in msgs if seqs.get(m["id"], 0) > folded] or msgs[-1:]
    try:
        res = llm.generate(
            step="summary", tier=prompt["meta"].get("model_tier", "small"), system=prompt["system"],
            contents=_summary_input(note, msgs, prompt["meta"]["budgets"]["transcript_chars"]),
            max_output_tokens=prompt["meta"].get("max_output_tokens", 400), conn=conn, run_id=run_id,
            user_id=uid, prompt_version=prompt["version"])
        text = _cap(res.text)
        if not text:
            raise ValueError("empty summary")
        return _store(conn, uid, session_id, text, "done", res.model, prompt["version"], upto)
    except Exception as e:  # noqa: BLE001 - summaries are best effort; log the class only
        logs.event("summary_failed", level="WARNING", session=logs.hash_id(session_id), error_type=logs.redact_exc(e))
        return _store(conn, uid, session_id, None, "failed", None, prompt["version"], upto)


def _summary_input(note: str | None, msgs, max_chars: int) -> str:
    head = f"<earlier_note>{note}</earlier_note>\n" if note else ""
    return head + "<transcript>\n" + _transcript(msgs, max_chars) + "\n</transcript>"


# ---------------------------------------------------------------------------------- rolling note of an open chat
def update_rolling_summary(conn: sqlite3.Connection, llm: LLM, session_id: int, *, edge_seq: int, every: int,
                           run_id: str | None = None) -> str | None:
    """A long OPEN chat (D51). `edge_seq` is the seq of the oldest message the prompt window still holds: every
    message before it is outside the window. Once `every` clean messages before the edge are not yet in the note,
    merge them into it with ONE small-model call. Returns the current note (None while the chat is short).
    Crisis turns are never folded in. Allowed to fail: the old note stays and the fold is retried next turn."""
    s = _session(conn, session_id)
    if s is None or every <= 0:
        return None
    uid, note, folded = s["user_id"], s["rolling_summary"], s["rolling_upto_seq"] or 0
    rows = conn.execute(f"SELECT id, role, content, created_at_app, seq FROM messages WHERE session_id=? AND "
                        f"user_id=? AND seq>? AND seq<? AND {NOT_CRISIS_SQL} ORDER BY seq",
                        (session_id, uid, folded, edge_seq)).fetchall()
    if len(rows) < every:
        return note
    prompt = load_summary_prompt()
    try:
        res = llm.generate(
            step="summary_rolling", tier=prompt["meta"].get("model_tier", "small"), system=prompt["system"],
            contents=_summary_input(note, rows, prompt["meta"]["budgets"]["transcript_chars"]),
            max_output_tokens=prompt["meta"].get("max_output_tokens", 400), conn=conn, run_id=run_id,
            user_id=uid, prompt_version=prompt["version"])
        text = _cap(res.text)
        if not text:
            raise ValueError("empty summary")
    except Exception as e:  # noqa: BLE001 - best effort; log the class only
        logs.event("rolling_summary_failed", level="WARNING", session=logs.hash_id(session_id),
                   error_type=logs.redact_exc(e))
        return note
    with atomic(conn):
        conn.execute("UPDATE sessions SET rolling_summary=?, rolling_upto_seq=? WHERE id=? AND user_id=?",
                     (text, rows[-1]["seq"], session_id, uid))
    logs.event("rolling_summary", session=logs.hash_id(session_id), folded=len(rows))
    return text


def _store(conn, user_id, session_id, summary, status, model, prompt_version, upto) -> str:
    with atomic(conn):
        conn.execute("UPDATE sessions SET summary=?, summary_status=?, summary_model=?, summary_prompt_version=?, "
                     "summary_upto_message_id=? WHERE id=? AND user_id=?",
                     (summary, status, model, prompt_version, upto, session_id, user_id))
    logs.event("summary", session=logs.hash_id(session_id), status=status, model=model or "")
    return status


# ---------------------------------------------------------------------------------- previous-session context
@dataclass
class PreviousContext:
    summary: str | None = None                        # the previous session's summary, when done
    fallback_messages: list[dict] = field(default_factory=list)   # last 4 clean messages when no summary
    due_plans: list[FactRow] = field(default_factory=list)        # hints: plans whose date has passed
    prev_session_id: int | None = None
    source: str = "none"                              # summary | fallback | none | skipped_crisis


def previous_context(conn: sqlite3.Connection, user_id: int, session_id: int, today: date) -> PreviousContext:
    """What the prompt gets from before this session. No LLM call: failed/pending summaries fall back to messages."""
    ctx = PreviousContext(due_plans=facts_mod.due_plans(conn, user_id, today))
    prev = _prev_session(conn, user_id, session_id)
    if prev is None:
        return ctx
    ctx.prev_session_id = prev["id"]
    if prev["summary_status"] == "skipped_crisis":
        ctx.source = "skipped_crisis"
        return ctx
    if prev["summary_status"] == "done" and prev["summary"]:
        ctx.summary, ctx.source = prev["summary"], "summary"
        return ctx
    rows = _messages(conn, user_id, prev["id"], only_clean=True)[-FALLBACK_MESSAGES:]
    ctx.fallback_messages = [{"id": r["id"], "role": r["role"], "content": clip_text(r["content"], PER_MESSAGE_TOKENS)[0],
                              "created_at": datetime.fromisoformat(r["created_at_app"]).isoformat()} for r in rows]
    ctx.source = "fallback" if rows else "none"
    return ctx
