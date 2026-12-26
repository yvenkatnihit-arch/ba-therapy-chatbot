"""Continue an old chat (D53): reopen, which chat is current, the previous chat, dates of older turns."""
import json
from datetime import date

import pytest

from app import auth, db, vectorstore
from app.clock import Clock
from app.config import Settings
from app.generation.composer import ComposerInput, assemble
from app.llm import LLM, FakeBackend
from app.memory import sessions as S
from app.memory.dates import history_day
from app.memory.summary import previous_context, summarise_session
from app.pipeline import Pipeline
from app.types import BASearchResult

ST = Settings(llm_fake=True)


@pytest.fixture()
def users(conn):
    return auth.create_user(conn, "usera", "Pw#12345678", "IN"), auth.create_user(conn, "userb", "Pw#12345678", "IN")


def _turn(conn, sid, uid, text, clock, reply="ok"):
    S.save_user_message(conn, sid, uid, text, f"{sid}-{text[:12]}-{clock.now().isoformat()}", clock)
    S.save_assistant_message(conn, sid, uid, reply, clock, rendered_json=[{"text": reply, "labels": []}],
                             route="coaching")


def _row(conn, sid):
    return conn.execute("SELECT * FROM sessions WHERE id=?", (sid,)).fetchone()


def test_reopen_makes_the_old_chat_current_and_closes_the_open_one(conn, users):
    a, _ = users
    clock = Clock("2026-12-10")
    old = S.ensure_session(conn, a, clock, ST).id
    _turn(conn, old, a, "I'll try a walk on Monday", clock)
    clock.set_date("2026-12-17")
    cur = S.ensure_session(conn, a, clock, ST).id                      # date change: a new chat
    _turn(conn, cur, a, "Hello again", clock)
    assert _row(conn, old)["ended_at"] is not None and cur > old

    assert S.reopen_session(conn, a, old, clock) is True
    r_old, r_cur = _row(conn, old), _row(conn, cur)
    assert r_old["ended_at"] is None and r_old["summary_status"] == "open" and r_old["end_reason"] is None
    assert r_old["last_activity_at"].startswith("2026-12-17")           # gap and date rules count from now
    assert r_cur["ended_at"] is not None and r_cur["end_reason"] == "switched"
    assert r_cur["summary_status"] == "pending"                         # summarised later, as for any close

    assert S.ensure_session(conn, a, clock, ST).id == old              # the next message goes to the old chat
    rs = S.load_session_for_resume(conn, a, clock, ST)
    assert rs.session_id == old and [m["text"] for m in rs.messages][:1] == ["I'll try a walk on Monday"]
    assert [i.session_id for i in S.list_chats(conn, a, current_session_id=old)][:1] == [old]  # moves to the top
    assert conn.execute("SELECT COUNT(*) FROM sessions WHERE user_id=? AND ended_at IS NULL", (a,)).fetchone()[0] == 1


def test_reopen_refuses_another_users_chat_and_empty_chats(conn, users):
    a, b = users
    clock = Clock("2026-12-10")
    sb = S.ensure_session(conn, b, clock, ST).id
    _turn(conn, sb, b, "userb's chat", clock)
    sa = S.ensure_session(conn, a, clock, ST).id
    _turn(conn, sa, a, "usera's chat", clock)
    empty = S.ensure_session(conn, a, clock, ST, force_new=True).id
    assert S.reopen_session(conn, a, sb, clock) is False
    assert S.reopen_session(conn, a, empty, clock) is False
    assert S.reopen_session(conn, a, 9999, clock) is False
    assert _row(conn, empty)["ended_at"] is None                        # nothing was closed or changed
    assert _row(conn, sb)["ended_at"] is None and _row(conn, sb)["user_id"] == b


def test_previous_chat_is_the_one_just_left_and_a_new_chat_after_it(conn, users, settings):
    a, _ = users
    clock = Clock("2026-12-03")
    first = S.ensure_session(conn, a, clock, ST).id
    _turn(conn, first, a, "first chat", clock)
    clock.set_date("2026-12-10")
    second = S.ensure_session(conn, a, clock, ST).id
    _turn(conn, second, a, "second chat", clock)
    clock.set_date("2026-12-17")
    S.reopen_session(conn, a, first, clock)                             # continue the oldest chat
    info = S.ensure_session(conn, a, clock, ST)
    assert info.id == first and info.prev_session_id == second          # not "an older id than this one"
    llm = LLM(settings, backend=FakeBackend(lambda s, c, sch: "The user talked about the second chat."), clock=clock)
    assert summarise_session(conn, llm, second) == "done"
    assert previous_context(conn, a, first, clock.today()).summary == "The user talked about the second chat."
    _turn(conn, first, a, "continuing the first chat", clock)
    clock.advance(minutes=45)                                           # gap: the continued chat closes again
    new = S.ensure_session(conn, a, clock, ST)
    assert new.is_new and new.prev_session_id == first and _row(conn, first)["summary_status"] == "pending"


def test_a_continued_chat_is_summarised_again_with_its_new_messages(conn, users, settings):
    a, _ = users
    clock = Clock("2026-12-10")
    sid = S.ensure_session(conn, a, clock, ST).id
    _turn(conn, sid, a, "walking helps me", clock)
    S.close_session(conn, a, sid)
    llm1 = LLM(settings, backend=FakeBackend(lambda s, c, sch: "Walking helps."), clock=clock)
    assert summarise_session(conn, llm1, sid) == "done"
    clock.set_date("2026-12-17")
    S.reopen_session(conn, a, sid, clock)
    _turn(conn, sid, a, "I also started cooking again", clock)
    S.close_session(conn, a, sid)
    seen = []
    llm2 = LLM(settings, backend=FakeBackend(lambda s, c, sch: seen.append(c) or "Walking and cooking."), clock=clock)
    assert summarise_session(conn, llm2, sid) == "done"
    assert "cooking again" in seen[0] and _row(conn, sid)["summary"] == "Walking and cooking."


def test_history_day_labels_only_earlier_days():
    today = date(2026, 12, 17)
    assert history_day("2026-12-17T09:00:00", today) == ""
    assert history_day("2026-12-16T21:00:00", today) == "Wed 16 Dec, yesterday"
    assert history_day("2026-12-10T10:00:00", today) == "Thu 10 Dec, last week"
    assert history_day("2026-12-02T10:00:00", today) == "Wed 2 Dec"
    assert history_day("2025-12-02T10:00:00", today) == "Tue 2 Dec 2025"


def test_composer_marks_only_turns_from_earlier_days():
    inp = ComposerInput(today=date(2026, 12, 17), user_message="hi",
                        history=[("user", "I'll walk tomorrow", "Thu 10 Dec, last week"), ("assistant", "Great", ""),
                                 ("user", "old style two-tuple")])
    content, _, _ = assemble(inp)
    assert '<turn role="user" day="Thu 10 Dec, last week">I\'ll walk tomorrow</turn>' in content
    assert '<turn role="assistant">Great</turn>' in content and '<turn role="user">old style two-tuple</turn>' in content


def test_pipeline_continued_chat_sends_day_labels_and_no_stale_suggestion(tmp_path):
    path = tmp_path / "p.db"
    conn = db.connect(path)
    db.init_schema(conn)
    clock = Clock("2026-12-10")
    settings = Settings(llm_fake=True, log_hmac_salt="s", guardrail_profile="D")
    uid = auth.create_user(conn, "alex", "Pw#12345678", "IN")
    analyzer_inputs, composer_inputs = [], []

    def h(system, contents, schema):
        if "safety-and-understanding" in (system or ""):
            analyzer_inputs.append(contents)
            return json.dumps({"safety": {"label": "coaching", "confidence": 0.95}, "kb_query": "", "memory_query": "",
                               "new_facts": [], "status_updates": [], "time_ref": ""})
        if "summar" in (system or "").lower():
            return "The user planned a walk."
        composer_inputs.append(contents)
        return json.dumps({"segments": [{"text": "How about a 10-minute walk tomorrow?", "source_ids": ["NONE"]}],
                           "nothing_found": False, "asks_followup": True})
    llm = LLM(settings, backend=FakeBackend(h), clock=clock)
    ba = lambda *a, **k: BASearchResult(hits=[], nothing_found=True, top_dense=0.5)  # noqa: E731
    pipe = Pipeline(settings, llm, clock, db_path=str(path), ba_search=ba)
    pipe.handle_turn(conn, uid, "I feel stuck at home", "t1")
    old = S.load_session_for_resume(conn, uid, clock, settings).session_id
    clock.set_date("2026-12-17")
    pipe.handle_turn(conn, uid, "New week, new chat", "t2")
    assert S.reopen_session(conn, uid, old, clock)
    analyzer_inputs.clear()
    composer_inputs.clear()
    pipe.handle_turn(conn, uid, "ok, let's do that", "t3")
    assert S.load_session_for_resume(conn, uid, clock, settings).session_id == old
    assert analyzer_inputs and "<last_coach_reply>" not in analyzer_inputs[-1]   # last week's "tomorrow" is stale
    assert '<turn role="user" day="Thu 10 Dec, last week">I feel stuck at home</turn>' in composer_inputs[-1]
    pipe.handle_turn(conn, uid, "ok, let's do that", "t4")               # today's suggestion is sent again
    assert "<last_coach_reply>" in analyzer_inputs[-1]
    conn.close()
    vectorstore.close_all()
