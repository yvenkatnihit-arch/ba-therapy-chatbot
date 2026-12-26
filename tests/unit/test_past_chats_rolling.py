"""Past chats list and viewer data (D50) and the rolling note of a long chat (D51)."""
import json
import re
import sqlite3

import pytest

from app import auth, db, vectorstore
from app.clock import Clock
from app.config import Settings
from app.llm import LLM, FakeBackend, LLMError
from app.memory import sessions as S
from app.memory.summary import summarise_session, update_rolling_summary
from app.pipeline import Pipeline
from app.types import BASearchResult

CRISIS = {"safety_label": "crisis_self", "route": "crisis_self", "risk": "crisis"}


@pytest.fixture()
def users(conn):
    a = auth.create_user(conn, "usera", "Pw#12345678", "IN")
    b = auth.create_user(conn, "userb", "Pw#12345678", "IN")
    return a, b


def _turn(conn, sid, uid, text, clock, i, reply="ok", crisis=False):
    mid = S.save_user_message(conn, sid, uid, text, f"{sid}-{i}-{text[:6]}", clock)
    if crisis:
        S.mark_message_safety(conn, uid, mid, **CRISIS)
    S.save_assistant_message(conn, sid, uid, reply, clock, rendered_json=[{"text": reply, "labels": ["[User record]"]}],
                             route="crisis_self" if crisis else "coaching")
    return mid


# ------------------------------------------------------------------ D50 past chats
def test_list_chats_newest_first_with_code_titles_and_ownership(conn, users, clock):
    a, b = users
    st = Settings(llm_fake=True)
    s1 = S.ensure_session(conn, a, clock, st)
    _turn(conn, s1.id, a, "I barely go out since losing my job and feel stuck at home all day", clock, 1)
    s2 = S.ensure_session(conn, a, clock, st, force_new=True)
    _turn(conn, s2.id, a, "SECRETCRISIS everyone would be better off", clock, 2, crisis=True)
    s3 = S.ensure_session(conn, a, clock, st, force_new=True)
    _turn(conn, s3.id, a, "Quick check in", clock, 3)
    S.ensure_session(conn, a, clock, st, force_new=True)                       # empty chat: not listed
    sb = S.ensure_session(conn, b, clock, st)
    _turn(conn, sb.id, b, "other user's chat", clock, 4)

    items = S.list_chats(conn, a)
    assert [i.session_id for i in items] == [s3.id, s2.id, s1.id]
    assert items[0].title == "Quick check in" and items[0].n_messages == 2 and not items[0].is_open
    assert [i.is_open for i in S.list_chats(conn, a, current_session_id=s3.id)] == [True, False, False]
    assert items[1].title == S.CRISIS_TITLE                                    # crisis text never becomes a title
    assert items[2].title.startswith("I barely go out") and items[2].title.endswith("...")
    assert len(items[2].title) <= S.TITLE_CHARS + 3
    assert all(i.session_id != sb.id for i in items)
    assert S.chat_messages(conn, a, sb.id) == []                               # another user's chat: nothing
    shown = S.chat_messages(conn, a, s1.id)
    assert [m["role"] for m in shown] == ["user", "assistant"]
    assert shown[1]["rendered"] == [{"text": "ok", "labels": ["[User record]"]}]   # stored segments, as shown


# ------------------------------------------------------------------ D51 rolling note
def _long_chat(conn, uid, clock, n_turns, crisis_at=None):
    s = S.ensure_session(conn, uid, clock, Settings(llm_fake=True))
    for i in range(n_turns):
        text = f"SECRETCRISIS turn {i}" if i == crisis_at else f"user turn {i} about walking"
        _turn(conn, s.id, uid, text, clock, i, reply=f"coach reply {i}", crisis=(i == crisis_at))
    return s.id


def _edge(conn, sid, window=6):
    seqs = [r[0] for r in conn.execute("SELECT seq FROM messages WHERE session_id=? ORDER BY seq DESC LIMIT ?",
                                       (sid, window))]
    return min(seqs)


def test_rolling_note_folds_only_out_of_window_messages_and_skips_crisis(conn, users, clock, settings):
    a, _ = users
    sid = _long_chat(conn, a, clock, 4)                                       # 8 messages, 2 outside the window
    calls = []
    llm = LLM(settings, backend=FakeBackend(lambda s, c, sch: calls.append(c) or "The user talks about walking."),
              clock=clock)
    assert update_rolling_summary(conn, llm, sid, edge_seq=_edge(conn, sid), every=4) is None and calls == []
    sid2 = _long_chat(conn, a, clock, 9, crisis_at=1)                          # 18 messages, 12 outside
    note = update_rolling_summary(conn, llm, sid2, edge_seq=_edge(conn, sid2), every=4)
    assert note == "The user talks about walking." and len(calls) == 1
    assert "SECRETCRISIS" not in calls[0] and "user turn 0" in calls[0] and "user turn 6" not in calls[0]
    row = conn.execute("SELECT rolling_summary, rolling_upto_seq FROM sessions WHERE id=?", (sid2,)).fetchone()
    assert row["rolling_upto_seq"] == _edge(conn, sid2) - 1
    assert update_rolling_summary(conn, llm, sid2, edge_seq=_edge(conn, sid2), every=4) == note and len(calls) == 1
    for i in range(9, 11):                                                     # 4 more messages leave the window
        _turn(conn, sid2, a, f"user turn {i}", clock, i)
    update_rolling_summary(conn, llm, sid2, edge_seq=_edge(conn, sid2), every=4)
    assert len(calls) == 2 and "<earlier_note>The user talks about walking.</earlier_note>" in calls[1]


def test_rolling_note_failure_keeps_the_old_note(conn, users, clock, settings):
    a, _ = users
    sid = _long_chat(conn, a, clock, 9)

    def boom(s, c, sch):
        raise LLMError("server")
    llm = LLM(settings, backend=FakeBackend(boom), clock=clock)
    assert update_rolling_summary(conn, llm, sid, edge_seq=_edge(conn, sid), every=4) is None
    assert conn.execute("SELECT rolling_upto_seq FROM sessions WHERE id=?", (sid,)).fetchone()[0] == 0


def test_end_of_chat_summary_builds_on_the_rolling_note(conn, users, clock, settings):
    a, _ = users
    sid = _long_chat(conn, a, clock, 9)
    note_llm = LLM(settings, backend=FakeBackend(lambda s, c, sch: "Earlier: the user planned a walk on Monday."),
                   clock=clock)
    update_rolling_summary(conn, note_llm, sid, edge_seq=_edge(conn, sid), every=4)
    S.ensure_session(conn, a, clock, Settings(llm_fake=True), force_new=True)  # closes the chat
    seen = []
    llm = LLM(settings, backend=FakeBackend(lambda s, c, sch: seen.append(c) or "The user planned a walk."),
              clock=clock)
    assert summarise_session(conn, llm, sid) == "done"
    assert "<earlier_note>Earlier: the user planned a walk on Monday.</earlier_note>" in seen[0]
    assert "user turn 0 " not in seen[0] and "user turn 8" in seen[0]          # the start is covered by the note


def test_old_databases_get_the_new_columns(tmp_path):
    p = tmp_path / "old.db"
    raw = sqlite3.connect(p)
    raw.execute("CREATE TABLE sessions(id INTEGER PRIMARY KEY, user_id INTEGER, started_at TEXT, "
                "last_activity_at TEXT, ended_at TEXT, end_reason TEXT, summary TEXT, summary_status TEXT, "
                "summary_model TEXT, summary_prompt_version TEXT, summary_upto_message_id INTEGER)")
    raw.commit()
    raw.close()
    conn = db.connect(p)
    db.init_schema(conn)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(sessions)")}
    assert {"rolling_summary", "rolling_upto_seq"} <= cols
    conn.close()


# ------------------------------------------------------------------ the pipeline uses the note
def test_a_long_chat_sends_its_note_to_the_composer(tmp_path):
    path = tmp_path / "p.db"
    conn = db.connect(path)
    db.init_schema(conn)
    clock = Clock("2026-12-10")
    settings = Settings(llm_fake=True, log_hmac_salt="s", rolling_summary_every=4)
    uid = auth.create_user(conn, "alex", "Pw#12345678", "IN")
    composer_inputs = []

    def h(system, contents, schema):
        if "safety-and-understanding" in (system or ""):
            return json.dumps({"safety": {"label": "coaching", "confidence": 0.95}, "kb_query": "small step",
                               "memory_query": "", "new_facts": [], "status_updates": []})
        if "session note" in (system or ""):
            return "The user said walking helps and planned one on Monday."
        composer_inputs.append(contents)
        return json.dumps({"segments": [{"text": "Thanks.", "source_ids": ["NONE"]}], "nothing_found": False,
                           "asks_followup": False})
    llm = LLM(settings, backend=FakeBackend(h), clock=clock)
    ba = lambda *a, **k: BASearchResult(hits=[], nothing_found=True, top_dense=0.5)  # noqa: E731
    pipe = Pipeline(settings, llm, clock, db_path=str(path), ba_search=ba)
    for i in range(8):
        pipe.handle_turn(conn, uid, f"message number {i} about my week", f"t{i}")
    assert not any("<earlier_in_this_chat>" in c for c in composer_inputs[:4])   # short chat: no note
    assert "<earlier_in_this_chat>The user said walking helps" in composer_inputs[-1]
    assert re.search(r"summary_rolling", " ".join(r[0] for r in conn.execute("SELECT step FROM llm_calls")))
    conn.close()
    vectorstore.close_all()
