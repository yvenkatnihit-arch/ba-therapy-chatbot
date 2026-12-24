"""Append-only user facts with history (PLAN 4.1). Code validates and writes; the LLM only proposes FactOps.

Invariants:
- Every query filters by user_id. History is never deleted: a change demotes the old row (is_current=0) and
  inserts a new one in the SAME transaction, so the unique current-slot index always holds.
- Dates come from `resolve_date(when_text, today)`; the LLM never supplies a date.
- `update_status` may only target an OPEN fact (planned/active, current) of this user; invented ids are rejected.
- confidence < 0.5 means "ask the user": nothing is written (kind='needs_confirmation').
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import date, datetime

from app import logs
from app.types import FactOp, FactRow

from . import slots
from .dates import resolve_date
from .fact_render import fact_label_line
from .txn import atomic

__all__ = ["FactChange", "UserRecord", "RecordItem", "apply_fact_ops", "open_facts", "current_facts", "due_plans",
           "fact_history", "fact_label_line", "format_user_record", "get_fact", "MIN_CONFIDENCE"]

MIN_CONFIDENCE = 0.5
OPEN_STATUSES = ("planned", "active")
_UPDATE_TARGETS = {"done", "skipped", "cancelled", "rescheduled", "retracted"}
_DEFAULT_STATUS = {"planned_activity": "planned", "completed_activity": "done", "goal": "active",
                   "value": "active", "mood_rating": "active", "support_contact": "active"}
_PAST_TYPES = {"completed_activity", "mood_rating"}      # bare weekday names refer to the past
_MAX_TEXT = 200
_COLS = ("id,fact_type,slot_key,value_text,status,event_date,numeric_value,reported_at,is_current,"
         "change_kind,supersedes_id,source_message_id")


@dataclass
class FactChange:
    """kind: new | update | correction | status_change | retraction | noop | needs_confirmation | rejected."""
    kind: str
    op: FactOp
    fact_id: int | None = None       # row written, or the existing row for noop
    prev_id: int | None = None       # row it superseded
    slot_key: str = ""
    reason: str = ""                 # machine reason, never user text

    @property
    def written(self) -> bool:
        return self.kind in {"new", "update", "correction", "status_change", "retraction"}


@dataclass
class RecordItem:
    ref: str            # "R1"
    fact_id: int
    line: str
    is_due: bool = False


@dataclass
class UserRecord:
    items: list[RecordItem] = field(default_factory=list)
    id_map: dict[str, int] = field(default_factory=dict)     # "R1" -> fact id
    text: str = ""
    truncated: bool = False


# ---------------------------------------------------------------------------------- row mapping
def _row_to_fact(r: sqlite3.Row) -> FactRow:
    return FactRow(
        id=r["id"], fact_type=r["fact_type"], slot_key=r["slot_key"], value_text=r["value_text"],
        status=r["status"], event_date=date.fromisoformat(r["event_date"]) if r["event_date"] else None,
        numeric_value=r["numeric_value"], reported_at=datetime.fromisoformat(r["reported_at"]),
        is_current=bool(r["is_current"]), change_kind=r["change_kind"], supersedes_id=r["supersedes_id"],
        source_message_id=r["source_message_id"])


def get_fact(conn: sqlite3.Connection, user_id: int, fact_id: int) -> FactRow | None:
    r = conn.execute(f"SELECT {_COLS} FROM facts WHERE id=? AND user_id=?", (fact_id, user_id)).fetchone()
    return _row_to_fact(r) if r else None


# ---------------------------------------------------------------------------------- queries
def open_facts(conn: sqlite3.Connection, user_id: int, limit: int | None = None) -> list[FactRow]:
    """Planned/active facts the analyzer may reference by id."""
    q = (f"SELECT {_COLS} FROM facts WHERE user_id=? AND is_current=1 AND status IN ('planned','active') "
         "ORDER BY (event_date IS NULL), event_date, id")
    rows = conn.execute(q + (" LIMIT ?" if limit else ""), (user_id, limit) if limit else (user_id,)).fetchall()
    return [_row_to_fact(r) for r in rows]


def current_facts(conn: sqlite3.Connection, user_id: int, fact_type: str | None = None,
                  limit: int | None = None) -> list[FactRow]:
    """Latest version of every slot, excluding retracted ones. Newest report first."""
    q = f"SELECT {_COLS} FROM facts WHERE user_id=? AND is_current=1 AND status!='retracted'"
    args: list = [user_id]
    if fact_type:
        q += " AND fact_type=?"
        args.append(fact_type)
    q += " ORDER BY reported_at DESC, id DESC"
    if limit:
        q += " LIMIT ?"
        args.append(limit)
    return [_row_to_fact(r) for r in conn.execute(q, args).fetchall()]


def due_plans(conn: sqlite3.Connection, user_id: int, today: date) -> list[FactRow]:
    """Plans still marked planned whose date has passed: the bot asks how they went."""
    rows = conn.execute(
        f"SELECT {_COLS} FROM facts WHERE user_id=? AND is_current=1 AND status='planned' "
        "AND event_date IS NOT NULL AND event_date < ? ORDER BY event_date, id",
        (user_id, today.isoformat())).fetchall()
    return [_row_to_fact(r) for r in rows]


def fact_history(conn: sqlite3.Connection, user_id: int, slot_key: str) -> list[FactRow]:
    """All versions of a slot, oldest first (the append-only chain)."""
    rows = conn.execute(f"SELECT {_COLS} FROM facts WHERE user_id=? AND slot_key=? ORDER BY id",
                        (user_id, slot_key)).fetchall()
    return [_row_to_fact(r) for r in rows]


# ---------------------------------------------------------------------------------- writes
def _insert(conn, user_id, *, fact_type, slot_key, value_text, status, event_date, numeric_value, reported_at,
            source_message_id, session_id, supersedes_id, change_kind, confidence) -> int:
    cur = conn.execute(
        "INSERT INTO facts(user_id,fact_type,slot_key,value_text,status,event_date,numeric_value,reported_at,"
        "source_message_id,session_id,supersedes_id,is_current,change_kind,confidence) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?,1,?,?)",
        (user_id, fact_type, slot_key, value_text, status, event_date.isoformat() if event_date else None,
         numeric_value, reported_at.isoformat(timespec="seconds"), source_message_id, session_id, supersedes_id,
         change_kind, confidence))
    return cur.lastrowid


def _next_goal_slot(conn, user_id: int, value_text: str) -> str:
    norm = slots.normalise_value(value_text)
    top = 0
    for r in conn.execute("SELECT slot_key, value_text FROM facts WHERE user_id=? AND fact_type='goal'",
                          (user_id,)):
        if slots.normalise_value(r["value_text"]) == norm:
            return r["slot_key"]
        top = max(top, slots.goal_number(r["slot_key"]))
    return slots.goal_slot(top + 1)


def _apply_new(conn, user_id, op: FactOp, today: date, reported_at: datetime, source_message_id, session_id):
    ft = op.fact_type
    if ft is None:
        return FactChange("rejected", op, reason="missing_fact_type")
    value = (op.value_text or "").strip()[:_MAX_TEXT]
    numeric = op.numeric_value
    if ft == "mood_rating":
        if numeric is None or not 0 <= numeric <= 10:
            return FactChange("rejected", op, reason="bad_mood_value")
        value = value or f"mood {numeric:g}/10"
    elif not value:
        return FactChange("rejected", op, reason="missing_value")
    if op.confidence < MIN_CONFIDENCE:
        return FactChange("needs_confirmation", op, reason="low_confidence")
    status = op.status or _DEFAULT_STATUS[ft]

    event_date: date | None = None
    if ft in {"planned_activity", "completed_activity", "mood_rating"}:
        if op.when_text:
            past = ft in _PAST_TYPES or status in {"done", "skipped"}      # past-tense: "on Monday" = last Monday
            event_date = resolve_date(op.when_text, today, past=past)
            if event_date is None:
                return FactChange("needs_confirmation", op, reason="date_unresolved")
        elif ft in _PAST_TYPES or status in {"done", "skipped"}:
            event_date = today

    if ft in {"planned_activity", "completed_activity"}:
        slot = slots.activity_slot(value, event_date)
    elif ft == "value":
        slot = slots.value_slot(value)
    elif ft == "mood_rating":
        slot = slots.mood_slot(event_date or today)
    elif ft == "support_contact":
        slot = slots.contact_slot(value)
    else:
        slot = _next_goal_slot(conn, user_id, value)

    cur = conn.execute(f"SELECT {_COLS} FROM facts WHERE user_id=? AND slot_key=? AND is_current=1",
                       (user_id, slot)).fetchone()
    kind, prev_id = "new", None
    if cur is not None:
        old = _row_to_fact(cur)
        k = slots.kind_for(ft)
        same_value = slots.value_signature(old.value_text, k) == slots.value_signature(value, k)
        same_num = (old.numeric_value or 0) == (numeric or 0)
        if old.status == status and same_value and same_num:
            return FactChange("noop", op, fact_id=old.id, slot_key=slot, reason="duplicate")
        if old.status == "retracted":
            kind = "update"
        elif same_value and same_num:
            kind = "status_change"
        else:
            kind = "correction"
        prev_id = old.id
        conn.execute("UPDATE facts SET is_current=0 WHERE id=? AND user_id=?", (old.id, user_id))
    new_id = _insert(conn, user_id, fact_type=ft, slot_key=slot, value_text=value, status=status,
                     event_date=event_date, numeric_value=numeric, reported_at=reported_at,
                     source_message_id=source_message_id, session_id=session_id, supersedes_id=prev_id,
                     change_kind=kind, confidence=op.confidence)
    return FactChange(kind, op, fact_id=new_id, prev_id=prev_id, slot_key=slot)


def _apply_update(conn, user_id, op: FactOp, today: date, reported_at: datetime, source_message_id, session_id
                  ) -> list[FactChange]:
    if op.fact_id is None:
        return [FactChange("rejected", op, reason="missing_fact_id")]
    old = get_fact(conn, user_id, op.fact_id)            # scoped to this user: foreign ids look unknown
    if old is None:
        return [FactChange("rejected", op, reason="unknown_fact_id")]
    if not old.is_current or old.status not in OPEN_STATUSES:
        return [FactChange("rejected", op, fact_id=old.id, slot_key=old.slot_key, reason="not_open")]
    if op.status not in _UPDATE_TARGETS:
        return [FactChange("rejected", op, fact_id=old.id, slot_key=old.slot_key, reason="invalid_status")]
    if op.confidence < MIN_CONFIDENCE:
        return [FactChange("needs_confirmation", op, fact_id=old.id, slot_key=old.slot_key,
                           reason="low_confidence")]
    kind = "retraction" if op.status == "retracted" else "status_change"
    conn.execute("UPDATE facts SET is_current=0 WHERE id=? AND user_id=?", (old.id, user_id))
    new_id = _insert(conn, user_id, fact_type=old.fact_type, slot_key=old.slot_key, value_text=old.value_text,
                     status=op.status, event_date=old.event_date, numeric_value=old.numeric_value,
                     reported_at=reported_at, source_message_id=source_message_id, session_id=session_id,
                     supersedes_id=old.id, change_kind=kind, confidence=op.confidence)
    out = [FactChange(kind, op, fact_id=new_id, prev_id=old.id, slot_key=old.slot_key)]
    if op.status == "rescheduled" and old.fact_type == "planned_activity":
        out.append(_rescheduled_to(conn, user_id, op, old, today, reported_at, source_message_id, session_id))
    return out


def _rescheduled_to(conn, user_id, op: FactOp, old: FactRow, today: date, reported_at: datetime,
                    source_message_id, session_id) -> FactChange:
    """D56: "move the run to Sunday" keeps the old plan as rescheduled AND writes the plan on its new date (code
    resolves the date). No usable date: the bot asks (needs_confirmation); the old plan is still marked moved."""
    new_date = resolve_date(op.when_text, today) if op.when_text else None
    if new_date is None or new_date == old.event_date:
        return FactChange("needs_confirmation", op, fact_id=old.id, slot_key=old.slot_key,
                          reason="reschedule_date_unresolved")
    follow = FactOp(op="new", fact_type="planned_activity", value_text=old.value_text, status="planned",
                    when_text=new_date.isoformat(), numeric_value=old.numeric_value, confidence=op.confidence)
    return _apply_new(conn, user_id, follow, today, reported_at, source_message_id, session_id)


def apply_fact_ops(conn: sqlite3.Connection, user_id: int, ops: list[FactOp], *, today: date,
                   reported_at: datetime, source_message_id: int | None = None,
                   session_id: int | None = None) -> list[FactChange]:
    """Validate and write ops in ONE transaction (or a savepoint inside the caller's). Returns one change per op,
    plus one for the new plan of a reschedule (D56)."""
    changes: list[FactChange] = []
    with atomic(conn):
        for op in ops:
            if op.op == "update_status":
                changes += _apply_update(conn, user_id, op, today, reported_at, source_message_id, session_id)
            else:
                changes.append(_apply_new(conn, user_id, op, today, reported_at, source_message_id, session_id))
    counts: dict[str, int] = {}
    for c in changes:
        counts[c.kind] = counts.get(c.kind, 0) + 1
    logs.event("fact_ops", user=logs.hash_id(user_id), n_ops=len(ops), **{f"n_{k}": v for k, v in counts.items()})
    return changes


# ---------------------------------------------------------------------------------- prompt record
def format_user_record(conn: sqlite3.Connection, user_id: int, today: date, max_tokens: int = 400,
                       max_facts: int = 12) -> UserRecord:
    """Due plans first, then the most recent current facts (<= max_facts), as R1.. ids mapped to fact ids.

    Items are cut whole when the chars/4 token estimate would exceed `max_tokens`.
    """
    due = due_plans(conn, user_id, today)
    due_ids = {f.id for f in due}
    rest = [f for f in current_facts(conn, user_id) if f.id not in due_ids]
    rec = UserRecord()
    used = 0
    for f in [*due, *rest][:max_facts]:
        line = fact_label_line(f, today)
        cost = (len(line) + 8) // 4 + 1
        if used + cost > max_tokens and rec.items:
            rec.truncated = True
            break
        ref = f"R{len(rec.items) + 1}"
        rec.items.append(RecordItem(ref=ref, fact_id=f.id, line=line, is_due=f.id in due_ids))
        rec.id_map[ref] = f.id
        used += cost
    rec.text = "\n".join(f"[{i.ref}] {i.line}" for i in rec.items)
    return rec
