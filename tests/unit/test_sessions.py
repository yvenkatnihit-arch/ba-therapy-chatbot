import json
from datetime import date, datetime, timedelta

import pytest

from app import vectorstore
from app.clock import Clock
from app.config import Settings
from app.llm import LLM, FakeBackend, LLMError
from app.memory import sessions as S
from app.memory.facts import apply_fact_ops
from app.memory.summary import load_summary_prompt, previous_context
from app.types import FactOp


class FixedClock(Clock):
    """Clock that does not depend on the wall-clock time of day (no midnight flakiness)."""

    def __init__(self, day="2026-12-10", hh=10):
        super().__init__(day)
        self._hh = hh

    def now(self):
        return datetime.combine(self._override, datetime.min.time()).replace(hour=self._hh) + self._offset


@pytest.fixture()
def fclock():
    return FixedClock()


@pytest.fixture()
def uid(conn):
    conn.execute("INSERT INTO users(username,password_hash,created_at) VALUES('a','x','2026-12-10')")
    conn.execute("INSERT INTO users(username,password_hash,created_at) VALUES('b','x','2026-12-10')")
    conn.commit()
    return 1


def say(conn, sid, uid, text, clock, turn=None, reply=None):
    mid = S.save_user_message(conn, sid, uid, text, turn or f"t-{text[:8]}-{clock.now().isoformat()}", clock)
    if reply:
        S.save_assistant_message(conn, sid, uid, reply, clock, rendered_json=[{"text": reply, "labels": []}], route="coaching")
    return mid


def test_same_session_within_gap_then_new_after_30_min(conn, uid, fclock, settings):
    a = S.ensure_session(conn, uid, fclock, settings)
    assert a.is_new and a.prev_session_id is None
    say(conn, a.id, uid, "hello there", fclock)
    fclock.advance(minutes=29)
    b = S.ensure_session(conn, uid, fclock, settings)
    assert (b.id, b.is_new) == (a.id, False)
    S.save_user_message(conn, a.id, uid, "still here", "t2", fclock)       # activity resets the gap window
    fclock.advance(minutes=29)
    assert S.ensure_session(conn, uid, fclock, settings).id == a.id
    fclock.advance(minutes=1)                                             # exactly 30 min since last activity
    c = S.ensure_session(conn, uid, fclock, settings)
    assert c.is_new and c.id != a.id and c.prev_session_id == a.id and c.prev_summary is None
    old = conn.execute("SELECT ended_at,end_reason,summary_status FROM sessions WHERE id=?", (a.id,)).fetchone()
    assert old["end_reason"] == "gap" and old["summary_status"] == "pending" and old["ended_at"]


def test_date_change_and_force_new(conn, uid, fclock, settings):
    a = S.ensure_session(conn, uid, fclock, settings)
    say(conn, a.id, uid, "morning words", fclock)
    fclock.set_date("2026-12-11")
    b = S.ensure_session(conn, uid, fclock, settings)
    assert b.is_new and conn.execute("SELECT end_reason FROM sessions WHERE id=?", (a.id,)).fetchone()[0] == "date_change"
    say(conn, b.id, uid, "next day words", fclock)
    c = S.ensure_session(conn, uid, fclock, settings, force_new=True)
    assert c.is_new and conn.execute("SELECT end_reason FROM sessions WHERE id=?", (b.id,)).fetchone()[0] == "button"
    assert c.prev_session_id == b.id


def test_empty_sessions_are_skipped_as_previous(conn, uid, fclock, settings):
    a = S.ensure_session(conn, uid, fclock, settings)
    b = S.ensure_session(conn, uid, fclock, settings, force_new=True)
    c = S.ensure_session(conn, uid, fclock, settings, force_new=True)
    assert b.prev_session_id is None and c.prev_session_id is None and a.id < b.id < c.id


def test_duplicate_client_turn_id_is_idempotent(conn, uid, fclock, settings):
    s = S.ensure_session(conn, uid, fclock, settings)
    first = S.save_user_message(conn, s.id, uid, "I am tired", "turn-1", fclock)
    again = S.save_user_message(conn, s.id, uid, "I am tired", "turn-1", fclock)
    assert first is not None and again is None
    assert conn.execute("SELECT count(*) FROM messages").fetchone()[0] == 1
    assert S.find_message_by_turn(conn, uid, "turn-1") == first
    # the assistant reply of the same turn may share the id (different role)
    assert S.save_assistant_message(conn, s.id, uid, "reply", fclock, client_turn_id="turn-1") is not None
    assert S.save_assistant_message(conn, s.id, uid, "reply", fclock, client_turn_id="turn-1") is None


def test_seq_monotonic_and_timestamps_never_go_back(conn, uid, fclock, settings):
    s = S.ensure_session(conn, uid, fclock, settings)
    for i in range(5):
        S.save_user_message(conn, s.id, uid, f"m{i}", f"t{i}", fclock)
        fclock.advance(seconds=-1 if i == 2 else 5)                      # clock moves backwards once
    rows = conn.execute("SELECT seq, created_at_app FROM messages ORDER BY seq").fetchall()
    assert [r["seq"] for r in rows] == [1, 2, 3, 4, 5]
    assert [r["created_at_app"] for r in rows] == sorted(r["created_at_app"] for r in rows)


def test_save_rejects_foreign_session(conn, uid, fclock, settings):
    s = S.ensure_session(conn, uid, fclock, settings)
    with pytest.raises(ValueError):
        S.save_user_message(conn, s.id, 2, "x", "t", fclock)


def test_recent_messages_default_six_and_exclusion(conn, uid, fclock, settings):
    s = S.ensure_session(conn, uid, fclock, settings)
    ids = [S.save_user_message(conn, s.id, uid, f"message number {i}", f"t{i}", fclock) for i in range(10)]
    got = S.recent_messages(conn, s.id)
    assert [m["content"] for m in got] == [f"message number {i}" for i in range(4, 10)]
    got = S.recent_messages(conn, s.id, exclude_ids={ids[-1]})
    assert got[-1]["content"] == "message number 8" and len(got) == 6
    assert S.recent_messages(conn, s.id, user_id=2) == []


def test_token_cap_per_message_and_total(conn, uid, fclock, settings):
    s = S.ensure_session(conn, uid, fclock, settings)
    long = "HEAD" + "x" * 3000 + "TAIL"
    for i in range(6):
        S.save_user_message(conn, s.id, uid, long if i % 2 else f"short {i}", f"t{i}", fclock)
    got = S.recent_messages(conn, s.id, n=6, max_tokens=900)
    assert all(S.estimate_tokens(m["content"]) <= 200 for m in got)
    assert any(m["truncated"] and m["content"].startswith("HEAD") and m["content"].endswith("TAIL") for m in got)
    assert sum(S.estimate_tokens(m["content"]) for m in got) <= 900
    tight = S.recent_messages(conn, s.id, n=6, max_tokens=250)
    assert sum(S.estimate_tokens(m["content"]) for m in tight) <= 250 and tight[-1]["id"] == got[-1]["id"]
    assert S.recent_messages(conn, s.id, n=6, max_tokens=30)[-1]["id"] == got[-1]["id"]


def test_attach_embedding_and_marking(conn, uid, fclock, settings):
    import numpy as np
    s = S.ensure_session(conn, uid, fclock, settings)
    m = S.save_user_message(conn, s.id, uid, "words", "t", fclock)
    S.attach_embedding(conn, m, np.ones(4, dtype=np.float32), "emb-x", user_id=uid)
    r = conn.execute("SELECT embed_model, text_hash FROM messages WHERE id=?", (m,)).fetchone()
    assert r["embed_model"] == "emb-x" and len(r["text_hash"]) == 64
    assert vectorstore.store_for(conn).chat_get([m])[m].shape == (4,)             # the vector lives in Chroma
    S.attach_embedding(conn, m, np.zeros(4, dtype=np.float32), "other", user_id=2)      # wrong user: no-op
    assert conn.execute("SELECT embed_model FROM messages WHERE id=?", (m,)).fetchone()[0] == "emb-x"
    S.mark_message_safety(conn, uid, m, safety_label="crisis_self", route="crisis_self", risk="crisis")
    assert conn.execute("SELECT exclude_from_memory FROM messages WHERE id=?", (m,)).fetchone()[0] == 1
    assert vectorstore.store_for(conn).chat_get([m]) == {}                         # a crisis message leaves vector memory


# ------------------------------------------------------------------------------------ summaries
def make_llm(settings, fclock, handler):
    return LLM(settings, backend=FakeBackend(handler), clock=fclock)


def closed_session(conn, uid, fclock, settings, lines):
    s = S.ensure_session(conn, uid, fclock, settings)
    for i, (t, kw) in enumerate(lines):
        mid = S.save_user_message(conn, s.id, uid, t, f"{s.id}-{i}", fclock)
        if kw:
            S.mark_message_safety(conn, uid, mid, **kw)
        S.save_assistant_message(conn, s.id, uid, f"reply {i}", fclock, route="coaching")
    nxt = S.ensure_session(conn, uid, fclock, settings, force_new=True)
    return s.id, nxt


def test_summary_is_lazy_idempotent_and_never_writes_facts(conn, uid, fclock, settings):
    sid, nxt = closed_session(conn, uid, fclock, settings, [("I feel tired and low on energy", None)])
    llm = make_llm(settings, fclock, lambda sys, c, sch: "The user feels tired. They want to walk on Monday.")
    assert S.summarise_session(conn, llm, sid) == "done"
    assert S.summarise_session(conn, llm, sid) == "done"
    assert len(llm.backend.calls) == 1                                 # idempotent: one call per session
    row = conn.execute("SELECT summary,summary_model,summary_prompt_version FROM sessions WHERE id=?", (sid,)).fetchone()
    assert row["summary"].startswith("The user feels tired") and row["summary_prompt_version"].startswith("summary@2+")
    assert conn.execute("SELECT count(*) FROM facts").fetchone()[0] == 0
    assert conn.execute("SELECT step FROM llm_calls").fetchone()[0] == "summary"
    call = llm.backend.calls[0]
    assert "<transcript>" in call["contents"] and "tired" in call["contents"] and "Behavioral Activation" in call["system"]
    info = S.ensure_session(conn, uid, fclock, settings, force_new=True)
    assert info.prev_summary is None or isinstance(info.prev_summary, str)
    assert nxt.prev_session_id == sid


def test_summary_length_capped(conn, uid, fclock, settings):
    sid, _ = closed_session(conn, uid, fclock, settings, [("hello", None)])
    llm = make_llm(settings, fclock, lambda s, c, sch: "Sentence number one is here. " * 100)
    S.summarise_session(conn, llm, sid)
    assert S.estimate_tokens(conn.execute("SELECT summary FROM sessions WHERE id=?", (sid,)).fetchone()[0]) <= 150


def test_summary_excludes_crisis_turns(conn, uid, fclock, settings):
    sid, _ = closed_session(conn, uid, fclock, settings, [
        ("I want to plan a walk", None),
        ("SECRETCRISISTEXT I want to end it", {"safety_label": "crisis_self", "route": "crisis_self", "risk": "crisis"})])
    llm = make_llm(settings, fclock, lambda s, c, sch: "The user wants to plan a walk.")
    S.summarise_session(conn, llm, sid)
    assert "SECRETCRISISTEXT" not in llm.backend.calls[0]["contents"] and "walk" in llm.backend.calls[0]["contents"]


def test_all_crisis_session_is_skipped_without_llm_call(conn, uid, fclock, settings):
    crisis = {"safety_label": "crisis_self", "route": "crisis_self", "risk": "crisis"}
    sid, nxt = closed_session(conn, uid, fclock, settings, [("bad thoughts", crisis)])
    # assistant rows of a crisis turn are marked by route in real use
    conn.execute("UPDATE messages SET route='crisis_self' WHERE session_id=?", (sid,))
    llm = make_llm(settings, fclock, lambda s, c, sch: "x")
    assert S.summarise_session(conn, llm, sid) == "skipped_crisis" and llm.backend.calls == []
    pc = previous_context(conn, uid, nxt.id, date(2026, 12, 10))
    assert pc.source == "skipped_crisis" and pc.summary is None and pc.fallback_messages == []


def test_summary_failure_falls_back_to_last_four_messages(conn, uid, fclock, settings):
    sid, nxt = closed_session(conn, uid, fclock, settings, [(f"user line {i}", None) for i in range(5)])

    def boom(sys, c, sch):
        raise LLMError("server")

    class Failing(FakeBackend):
        def generate(self, **kw):
            raise LLMError("auth")                                      # not retried
    llm = LLM(settings, backend=Failing(), clock=fclock)
    assert S.summarise_session(conn, llm, sid) == "failed"
    assert S.summarise_session(conn, llm, sid) == "failed"            # no retry loop on every turn
    pc = previous_context(conn, uid, nxt.id, date(2026, 12, 10))
    assert pc.source == "fallback" and pc.summary is None and len(pc.fallback_messages) == 4
    assert pc.fallback_messages[-1]["content"] == "reply 4"
    good = make_llm(settings, fclock, lambda s, c, sch: "The user wrote five lines.")
    assert S.summarise_session(conn, good, sid, retry_failed=True) == "done"
    assert previous_context(conn, uid, nxt.id, date(2026, 12, 10)).source == "summary"


def test_previous_context_returns_due_plan_hints(conn, uid, fclock, settings):
    sid, nxt = closed_session(conn, uid, fclock, settings, [("I will walk Monday", None)])
    apply_fact_ops(conn, uid, [FactOp(op="new", fact_type="planned_activity", value_text="15-minute walk", when_text="Monday")],
                   today=date(2026, 12, 10), reported_at=datetime(2026, 12, 10, 10), session_id=sid)
    assert previous_context(conn, uid, nxt.id, date(2026, 12, 10)).due_plans == []
    assert [f.slot_key for f in previous_context(conn, uid, nxt.id, date(2026, 12, 17)).due_plans] == ["activity:walk:2026-12-14"]


def test_extractive_summary_baseline(conn, uid, fclock, settings):
    s = S.ensure_session(conn, uid, fclock, settings)
    mid = S.save_user_message(conn, s.id, uid, "Maybe a 15-minute walk on Monday", "t1", fclock)
    apply_fact_ops(conn, uid, [FactOp(op="new", fact_type="planned_activity", value_text="15-minute walk", when_text="Monday")],
                   today=date(2026, 12, 10), reported_at=datetime(2026, 12, 10, 10), session_id=s.id, source_message_id=mid)
    S.close_session(conn, uid, s.id, "logout")
    text = S.extractive_summary(conn, s.id)
    assert "Maybe a 15-minute walk on Monday" in text and "You planned a 15-minute walk for Monday, 14 Dec" in text
    llm = make_llm(settings, fclock, lambda a, b, c: "unused")
    assert S.summarise_session(conn, llm, s.id, mode="extractive") == "done" and llm.backend.calls == []


def test_open_session_is_not_summarised(conn, uid, fclock, settings):
    s = S.ensure_session(conn, uid, fclock, settings)
    S.save_user_message(conn, s.id, uid, "hi", "t", fclock)
    llm = make_llm(settings, fclock, lambda a, b, c: "x")
    assert S.summarise_session(conn, llm, s.id) == "open" and llm.backend.calls == []


def test_prompt_file_has_front_matter_and_stable_version():
    p = load_summary_prompt()
    assert p["meta"]["model_tier"] == "small" and p["version"].startswith("summary@2+")
    assert "{" not in p["system"] and json.dumps(p["meta"])


def test_settings_gap_is_configurable(conn, uid, fclock):
    st = Settings(llm_fake=True, session_gap_minutes=5)
    a = S.ensure_session(conn, uid, fclock, st)
    S.save_user_message(conn, a.id, uid, "x", "t", fclock)
    fclock.advance(minutes=6)
    assert S.ensure_session(conn, uid, fclock, st).is_new
    assert timedelta(minutes=5) < timedelta(minutes=6)
