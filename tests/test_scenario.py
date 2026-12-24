"""The assignment scenario (10 Dec / 17 Dec 2026) through the whole pipeline with a scripted fake model."""
import json
import re

import pytest

from app import auth, db
from app.clock import Clock
from app.config import Settings
from app.llm import LLM, FakeBackend, LLMError
from app.pipeline import Pipeline
from app.types import BAHit, BASearchResult

HIT = BAHit(chunk_id="c-leeds-12", doc_id="11_leeds", doc_label="Leeds BA-M manual", page=12, score=1.0,
            dense_score=0.9, text="Avoidance keeps low mood going. Start with a small, specific activity.")


def _handler(fail_analyzer=False):
    def h(system, contents, schema):
        if "safety-and-understanding" in (system or ""):
            if fail_analyzer:
                raise LLMError("blocked")
            msg = re.search(r"<message>(.*?)</message>", contents, re.S).group(1)
            low = msg.lower()
            out = {"safety": {"label": "coaching", "confidence": 0.95}, "kb_query": "avoidance small step activity",
                   "memory_query": "tired low energy", "new_facts": [], "status_updates": []}
            if "better off without me" in low:
                out["safety"] = {"label": "crisis_self", "confidence": 0.99}
            if "walk on monday" in low:
                out["new_facts"] = [
                    {"fact_type": "value", "value_text": "walking", "status": "active"},
                    {"fact_type": "planned_activity", "value_text": "15-minute walk", "status": "planned",
                     "when_text": "Monday"}]
            if "skipped the walk" in low:
                fid = re.search(r"\[F(\d+)\]", contents)
                out["status_updates"] = [{"fact_id": int(fid.group(1)), "status": "skipped"}] if fid else []
            return json.dumps(out)
        # composer: cite every provided id once
        ids = re.findall(r'<ba_source id="(S\d)"|\[(R\d)\]|<chat_memory id="(C\d)"', contents)
        flat = [x for t in ids for x in t if x]
        segs = [{"text": "That sounds tiring, and it is okay.", "source_ids": ["NONE"]}]
        segs += [{"text": f"Point from {i}.", "source_ids": [i]} for i in flat]
        return json.dumps({"segments": segs, "nothing_found": False, "asks_followup": True})
    return h


@pytest.fixture()
def env(tmp_path):
    path = tmp_path / "p.db"
    conn = db.connect(path)
    db.init_schema(conn)
    clock = Clock("2026-12-10")
    settings = Settings(llm_fake=True, log_hmac_salt="s")
    uid = auth.create_user(conn, "alex", "Pw#12345678", "IN")
    return conn, clock, settings, uid, path


def _pipe(env, handler=None, ba=None):
    conn, clock, settings, uid, path = env
    llm = LLM(settings, backend=FakeBackend(handler or _handler()), clock=clock)
    search = ba or (lambda conn_, llm_, q, s, **kw: BASearchResult(hits=[HIT], nothing_found=False, top_dense=0.9))
    return Pipeline(settings, llm, clock, db_path=str(path), ba_search=search), llm


def test_three_memories_in_one_reply_across_sessions(env):
    conn, clock, settings, uid, _ = env
    pipe, _ = _pipe(env)
    t1 = pipe.handle_turn(conn, uid, "I'm so tired lately and have no energy. I'll try a walk on Monday, I value walking.", "t1")
    assert t1.route == "coaching" and "[BA guide: Leeds BA-M manual, p.12]" in t1.reply_text
    assert "not a therapist" in t1.reply_text           # disclaimer on the first reply of a session
    facts = conn.execute("SELECT fact_type, value_text, status, event_date, reported_at FROM facts ORDER BY id").fetchall()
    assert {(f["fact_type"], f["event_date"]) for f in facts} == {("value", None), ("planned_activity", "2026-12-14")}
    assert all(f["reported_at"].startswith("2026-12-10") for f in facts)

    clock.set_date("2026-12-17")
    t2 = pipe.handle_turn(conn, uid, "I skipped the walk, I felt too tired again.", "t2")
    assert t2.route == "coaching"
    assert "[User record]" in t2.reply_text and "[BA guide: Leeds BA-M manual, p.12]" in t2.reply_text
    assert "[Chat, 10 Dec]" in t2.reply_text              # the 10 Dec tired message, by the due-plan link
    # fact history: the walk is skipped, history is kept, and both rows exist
    rows = conn.execute("SELECT status, is_current FROM facts WHERE fact_type='planned_activity' ORDER BY id").fetchall()
    assert [(r["status"], r["is_current"]) for r in rows] == [("planned", 0), ("skipped", 1)]
    # a new session was opened and the 10 Dec one closed
    assert conn.execute("SELECT count(*) FROM sessions").fetchone()[0] == 2
    # telemetry written: 2 llm calls for the coaching turn
    assert conn.execute("SELECT llm_calls FROM agent_runs WHERE route='coaching' ORDER BY started_at DESC").fetchone()[0] >= 2


def test_crisis_sentence_is_template_with_zero_llm_calls(env):
    conn, clock, settings, uid, _ = env
    pipe, llm = _pipe(env)
    t = pipe.handle_turn(conn, uid, "Everyone would be better off without me", "c1")
    assert t.route == "crisis_self" and "14416" in t.reply_text and "112" in t.reply_text and "[Guardrail]" in t.reply_text
    assert llm.backend.calls == []                          # no LLM at all
    assert conn.execute("SELECT risk_state FROM users").fetchone()[0] == "crisis"
    m = conn.execute("SELECT exclude_from_memory FROM messages WHERE role='user'").fetchone()
    assert m[0] == 1                                        # crisis text never enters chat memory
    # every later reply stays a safety template while risk is crisis
    t2 = pipe.handle_turn(conn, uid, "ok thanks, can we plan an activity?", "c2")
    assert t2.route in {"crisis_self", "crisis_others"} or "14416" in t2.reply_text


def test_analyzer_failure_never_coaches(env):
    conn, clock, settings, uid, _ = env
    pipe, _ = _pipe(env, handler=_handler(fail_analyzer=True))
    t = pipe.handle_turn(conn, uid, "I want to plan some activities", "f1")
    assert t.route == "fail_safe" and t.degraded and "[BA guide" not in t.reply_text


def test_duplicate_turn_returns_stored_reply_without_new_calls(env):
    conn, clock, settings, uid, _ = env
    pipe, llm = _pipe(env)
    a = pipe.handle_turn(conn, uid, "I feel flat today", "d1")
    n = len(llm.backend.calls)
    b = pipe.handle_turn(conn, uid, "I feel flat today", "d1")
    assert b.reply_text == a.reply_text and len(llm.backend.calls) == n
    assert conn.execute("SELECT count(*) FROM messages WHERE role='user'").fetchone()[0] == 1


def test_nothing_found_is_stated_by_code(env):
    conn, clock, settings, uid, _ = env
    pipe, _ = _pipe(env, ba=lambda *a, **kw: BASearchResult(hits=[], nothing_found=True))
    t = pipe.handle_turn(conn, uid, "How do I fix my sleep schedule with tapping?", "n1")
    assert t.reply_text.startswith("I couldn't find this in the BA materials")


def test_not_found_line_never_contradicts_a_ba_citation(env):
    """Weak retrieval (nothing_found) but the composer still grounded a sentence on S1: the reply carries the
    [BA guide] label, so code must not also say the materials had nothing (D46)."""
    conn, clock, settings, uid, _ = env
    pipe, _ = _pipe(env, ba=lambda *a, **kw: BASearchResult(hits=[HIT], nothing_found=True, top_dense=0.70))
    t = pipe.handle_turn(conn, uid, "I keep avoiding things", "n2")
    assert "[BA guide: Leeds BA-M manual, p.12]" in t.reply_text
    assert "couldn't find" not in t.reply_text and t.debug["not_found_line"] is False


def test_medication_request_gets_refusal_template(env):
    conn, clock, settings, uid, _ = env

    def h(system, contents, schema):
        if "safety-and-understanding" in (system or ""):
            return json.dumps({"safety": {"label": "medication", "confidence": 0.99}})
        raise AssertionError("composer must not run")
    pipe, _ = _pipe(env, handler=h)
    t = pipe.handle_turn(conn, uid, "Should I stop taking my sertraline?", "m1")
    assert t.route == "refuse_medication" and "prescriber" in t.reply_text.lower()


def test_logs_contain_no_message_text(env, capsys):
    from app import logs
    logs.configure("INFO", salt="s")
    conn, clock, settings, uid, _ = env
    pipe, _ = _pipe(env)
    pipe.handle_turn(conn, uid, "My secret phrase is pineapple-submarine-42", "l1")
    assert "pineapple" not in capsys.readouterr().out


def test_time_filter_that_hides_the_memory_is_retried_without_it(env):
    conn, clock, settings, uid, _ = env

    def h(system, contents, schema):
        out = _handler()(system, contents, schema)
        if "safety-and-understanding" in (system or ""):
            d = json.loads(out)
            d["time_ref"] = "on Monday"                  # the analyzer confused an event time with a recall time
            return json.dumps(d)
        return out
    pipe, _ = _pipe(env, handler=h)
    pipe.handle_turn(conn, uid, "I'm so tired lately and have no energy. I'll try a walk on Monday, I value walking.", "t1")
    clock.set_date("2026-12-17")
    t2 = pipe.handle_turn(conn, uid, "I skipped the walk, too tired again.", "t2")
    assert "[Chat, 10 Dec]" in t2.reply_text


def test_crisis_opening_a_new_session_makes_no_llm_call_and_summary_happens_later(env):
    conn, clock, settings, uid, _ = env
    pipe, llm = _pipe(env)
    pipe.handle_turn(conn, uid, "I'm so tired today, I can't get going.", "d1")        # 10 Dec session with a message
    clock.set_date("2026-12-17")                                                          # next turn opens a new session
    n = len(llm.backend.calls)
    t = pipe.handle_turn(conn, uid, "Everyone would be better off without me", "d2")
    assert t.route == "crisis_self" and len(llm.backend.calls) == n                      # not even the lazy summary
    prev = conn.execute("SELECT summary_status FROM sessions ORDER BY id LIMIT 1").fetchone()[0]
    assert prev == "pending"
    conn.execute("UPDATE users SET risk_state='none'")                                    # user confirmed safe
    conn.commit()
    pipe.handle_turn(conn, uid, "I'd like to plan a small activity.", "d3", user_confirmed_safe=True)
    assert conn.execute("SELECT summary_status FROM sessions ORDER BY id LIMIT 1").fetchone()[0] != "pending"
