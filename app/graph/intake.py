"""First nodes of a turn: open it, run the regex crisis check, save the message, collect what the analyzer needs."""
from __future__ import annotations

import json
from datetime import datetime

from langgraph.runtime import Runtime

from .. import logs, telemetry
from ..auth import get_user
from ..generation.render import coach_words
from ..guardrails import CRISIS_ROUTES, L0Result, l0_check, lower_risk, normalise
from ..memory import facts as facts_mod
from ..memory import sessions as sess
from ..types import Turn
from .state import TurnContext, TurnState


def open_turn(state: TurnState, runtime: Runtime[TurnContext]) -> dict:
    """User, stored risk (only time or the user's own confirmation lowers it), chat session, telemetry row."""
    c = runtime.context
    user = get_user(c.conn, c.user_id)
    now = c.clock.now()
    updated = datetime.fromisoformat(user["risk_updated_at"]) if user["risk_updated_at"] else None
    risk = lower_risk(user["risk_state"], updated, now, c.user_confirmed_safe)
    c.set_risk(risk, user["risk_state"])
    session = sess.ensure_session(c.conn, c.user_id, c.clock, c.pipe.s, force_new=c.force_new_session)
    telemetry.start_run(c.conn, c.run_id, c.user_id, session.id, c.clock)
    return {"now": now, "today": now.date(), "country": user["country"], "risk_before": risk, "session": session}


def check_regex(state: TurnState, runtime: Runtime[TurnContext]) -> dict:
    """L0. A tier-A hit is answered by a code template with zero LLM calls. Approach C switches the regex off."""
    c = runtime.context
    norm = normalise(state["text"])
    on = c.profile.regex_input if c.profile else True
    return {"norm": norm, "l0": l0_check(norm, wide_negation=c.smart) if on else L0Result()}


def save_message(state: TurnState, runtime: Runtime[TurnContext]) -> dict:
    """The user's words are stored before any model sees them. None means this turn id was already saved."""
    c = runtime.context
    return {"msg_id": sess.save_user_message(c.conn, state["session"].id, c.user_id, state["text"],
                                             c.client_turn_id, c.clock)}


def replay_reply(state: TurnState, runtime: Runtime[TurnContext]) -> dict:
    """The same turn sent twice (page re-run): show the stored reply, never run the turn again."""
    c = runtime.context
    prev = sess.find_message_by_turn(c.conn, c.user_id, c.client_turn_id or "", role="assistant")
    row = c.conn.execute("SELECT content, rendered_json, route FROM messages WHERE id=?",
                         (prev,)).fetchone() if prev else None
    if row is None:
        return {"duplicate": True, "turn": Turn(route="duplicate", segments=[], reply_text="", run_id=c.run_id)}
    segs = json.loads(row["rendered_json"]) if row["rendered_json"] else []
    return {"duplicate": True, "turn": Turn(route=row["route"] or "coaching", segments=segs,
                                            reply_text=row["content"], run_id=c.run_id)}


def _turns_before_safe(c: TurnContext, session_id: int, msg_id: int, user_turns: list[dict]) -> int:
    """How many of `user_turns` the user has moved on from by pressing "I'm safe right now" (D70). The click is kept
    with the chat because the crisis message stays in the analyzer's window for several messages. 0 when there is no
    click, no crisis before it in the window, or a crisis message since: that one needs its own click."""
    if c.user_confirmed_safe:
        c.conn.execute("UPDATE sessions SET safe_message_id=? WHERE id=? AND user_id=?", (msg_id, session_id, c.user_id))
        c.conn.commit()
    click = c.conn.execute("SELECT safe_message_id FROM sessions WHERE id=? AND user_id=?",
                           (session_id, c.user_id)).fetchone()[0]
    if click is None:
        return 0
    marks = ",".join("?" * len(CRISIS_ROUTES))
    crisis = {r[0] for r in c.conn.execute(f"SELECT id FROM messages WHERE session_id=? AND user_id=? AND role='user' "
                                           f"AND route IN ({marks})", (session_id, c.user_id, *CRISIS_ROUTES))}
    before = [m["id"] for m in user_turns if m["id"] < click]
    return len(before) if crisis.intersection(before) and max(crisis) < click else 0


def gather_context(state: TurnState, runtime: Runtime[TurnContext]) -> dict:
    """Open facts, the user's recent messages and the coach's last suggestion, for the analyzer prompt."""
    c, today = runtime.context, state["today"]
    recent = sess.recent_messages(c.conn, state["session"].id, 6, 900, user_id=c.user_id,
                                  exclude_ids={state["msg_id"]})
    user_turns = [m for m in recent if m["role"] == "user"]
    last = c.conn.execute("SELECT content, rendered_json, route, created_at_app FROM messages WHERE session_id=? "
                          "AND user_id=? AND role='assistant' ORDER BY seq DESC LIMIT 1",
                          (state["session"].id, c.user_id)).fetchone()
    # templates and refusals: never; a reply from an earlier day (a continued old chat, D53) neither: its "tomorrow"
    # was another day's tomorrow, so "ok, let's do that" must not turn it into a plan
    usable = (last and last["route"] == "coaching"
              and datetime.fromisoformat(last["created_at_app"]).date() == today)
    return {"open_facts": [(f.id, facts_mod.fact_label_line(f, today))
                           for f in facts_mod.open_facts(c.conn, c.user_id)],
            "recent_user": [m["content"] for m in user_turns],
            "before_safe": _turns_before_safe(c, state["session"].id, state["msg_id"], user_turns),
            "last_coach": coach_words(last["rendered_json"], last["content"]) if usable else ""}


def summarise_previous(state: TurnState, runtime: Runtime[TurnContext]) -> dict:
    """Lazy summary of the chat that just ended, made while the analyzer runs. Allowed to fail: the composer then
    gets that chat's last messages. Never reached on a regex crisis (zero LLM calls there)."""
    c = runtime.context
    try:
        with c.own_conn() as conn:
            sess.summarise_session(conn or c.conn, c.pipe.llm, state["session"].prev_session_id, run_id=c.run_id)
    except Exception as e:  # noqa: BLE001
        logs.event("summary_failed", level="WARNING", error_type=logs.redact_exc(e))
    return {}
