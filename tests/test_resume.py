"""Exact resume (PLAN 4.5): the reloaded chat equals what the user saw; replies are never regenerated."""
import json

import pytest

from app.memory import sessions as S
from tests.unit.test_sessions import FixedClock


@pytest.fixture()
def uid(conn):
    conn.execute("INSERT INTO users(username,password_hash,created_at) VALUES('a','x','2026-12-10')")
    conn.commit()
    return 1


def reply_segments(i):
    return [{"text": f"Reply {i} about your walk.", "labels": ["[Chat, 10 Dec]"]},
            {"text": "You planned a 15-minute walk for Monday, 14 Dec (noted 10 Dec)", "labels": ["[User record]"]}]


def converse(conn, uid, clock, settings, n=3):
    shown = []
    sess = S.ensure_session(conn, uid, clock, settings)
    for i in range(n):
        S.save_user_message(conn, sess.id, uid, f"user line {i}", f"turn-{i}", clock)
        shown.append(("user", f"user line {i}", None))
        segs = reply_segments(i)
        S.save_assistant_message(conn, sess.id, uid, " ".join(s["text"] for s in segs), clock, rendered_json=segs,
                                 route="coaching", safety_label="coaching", risk="none", prompt_version="composer@1+abc",
                                 run_id=f"r{i}", client_turn_id=f"turn-{i}")
        shown.append(("assistant", " ".join(s["text"] for s in segs), segs))
        clock.advance(minutes=2)
    return sess, shown


def test_resume_equals_shown(conn, uid, settings):
    clock = FixedClock()
    sess, shown = converse(conn, uid, clock, settings)
    clock.advance(minutes=5)
    st = S.load_session_for_resume(conn, uid, clock, settings)
    assert st.resumable and st.session_id == sess.id
    assert [(m["role"], m["text"], m["rendered"]) for m in st.messages] == shown
    assert [m["seq"] for m in st.messages] == list(range(1, 7))
    # resuming again changes nothing and calls no LLM
    again = S.load_session_for_resume(conn, uid, clock, settings)
    assert again.messages == st.messages
    assert S.ensure_session(conn, uid, clock, settings).id == sess.id


def test_rendered_json_round_trips_exactly_and_is_not_regenerated(conn, uid, settings):
    clock = FixedClock()
    sess = S.ensure_session(conn, uid, clock, settings)
    segs = [{"text": "Dates like \u201cMonday, 14 Dec\u201d and \u0905\u0915\u094d\u0937\u0930 survive", "labels": ["[BA guide: X, p.3]"]}]
    S.save_assistant_message(conn, sess.id, uid, "plain", clock, rendered_json=segs, route="coaching")
    raw = conn.execute("SELECT rendered_json FROM messages").fetchone()[0]
    assert json.loads(raw) == segs
    assert S.load_session_for_resume(conn, uid, clock, settings).messages[0]["rendered"] == segs


def test_user_message_survives_a_crash_before_the_reply(conn, uid, settings):
    clock = FixedClock()
    sess = S.ensure_session(conn, uid, clock, settings)
    S.save_user_message(conn, sess.id, uid, "written before the pipeline ran", "turn-x", clock)
    st = S.load_session_for_resume(conn, uid, clock, settings)           # pipeline crashed: no assistant row
    assert [(m["role"], m["text"]) for m in st.messages] == [("user", "written before the pipeline ran")]
    # the rerun with the same turn id does not duplicate it
    assert S.save_user_message(conn, sess.id, uid, "written before the pipeline ran", "turn-x", clock) is None


def test_expired_session_is_not_resumed_and_next_message_opens_a_new_one(conn, uid, settings):
    clock = FixedClock()
    sess, _ = converse(conn, uid, clock, settings)
    clock.advance(minutes=45)
    st = S.load_session_for_resume(conn, uid, clock, settings)
    assert not st.resumable and st.session_id is None and st.messages == []
    nxt = S.ensure_session(conn, uid, clock, settings)
    assert nxt.is_new and nxt.prev_session_id == sess.id


def test_new_day_is_not_resumed(conn, uid, settings):
    clock = FixedClock()
    converse(conn, uid, clock, settings)
    clock.set_date("2026-12-11")
    assert not S.load_session_for_resume(conn, uid, clock, settings).resumable


def test_no_sessions_and_other_users(conn, uid, settings):
    clock = FixedClock()
    conn.execute("INSERT INTO users(username,password_hash,created_at) VALUES('b','x','2026-12-10')")
    conn.commit()
    assert S.load_session_for_resume(conn, uid, clock, settings).session_id is None
    converse(conn, uid, clock, settings, n=1)
    assert S.load_session_for_resume(conn, 2, clock, settings).messages == []
