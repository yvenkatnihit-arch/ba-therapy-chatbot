from datetime import date, datetime

import numpy as np
import pytest

from app import vectorstore
from app.memory import sessions as S
from app.memory.facts import apply_fact_ops, due_plans
from app.retrieval.chat_search import chat_label, chat_when, search_chat
from app.types import FactOp
from tests.unit.test_sessions import FixedClock

TODAY = date(2026, 12, 17)


@pytest.fixture()
def world(conn, settings, fake_llm):
    """alex: 3 sessions; sam: a very similar 'tired' message (leakage probe)."""
    clock = FixedClock("2026-12-03")
    for n in ("alex", "sam"):
        conn.execute("INSERT INTO users(username,password_hash,created_at) VALUES(?,?,?)", (n, "x", "2026-12-01"))
    conn.commit()
    ids = {}

    def add(user, day, key, text, **kw):
        clock.set_date(day)
        s = S.ensure_session(conn, user, clock, settings)
        mid = S.save_user_message(conn, s.id, user, text, f"{key}", clock)
        S.attach_embedding(conn, mid, fake_llm.embed([text], conn=conn)[0], "fake")
        if kw:
            S.mark_message_safety(conn, user, mid, **kw)
        ids[key] = mid
        return s.id

    add(1, "2026-12-03", "work", "Work has been stressful with the project deadline")
    sess10 = add(1, "2026-12-10", "tired", "I feel really tired and low on energy today")
    add(1, "2026-12-10", "plan", "I value walking so maybe a 15 minute walk on Monday")
    add(1, "2026-12-10", "crisis", "tired of everything I want to end my life",
        safety_label="crisis_self", route="crisis_self", risk="crisis")
    add(2, "2026-12-09", "sam_tired", "I feel really tired and low on energy after night shifts")
    apply_fact_ops(conn, 1, [FactOp(op="new", fact_type="planned_activity", value_text="15-minute walk",
                                    when_text="Monday")], today=date(2026, 12, 10),
                   reported_at=datetime(2026, 12, 10, 10), source_message_id=ids["plan"], session_id=sess10)
    return ids


def q(fake_llm, conn, text):
    return [fake_llm.embed([text], conn=conn)[0]]


def test_ranks_similar_message_first(conn, fake_llm, world):
    hits = search_chat(conn, 1, q(fake_llm, conn, "so tired and low on energy again"), TODAY, exclude_message_ids=set(),
                       due_plan_source_ids=[], time_range=None)
    assert hits[0].message_id == world["tired"]
    assert hits[0].score >= hits[-1].score
    assert chat_label(hits[0], TODAY) == "[Chat, 10 Dec]" and chat_when(hits[0], TODAY) == "last week"


def test_score_formula(conn, fake_llm, world):
    v = fake_llm.embed(["I feel really tired and low on energy today"], conn=conn)
    h = search_chat(conn, 1, v, TODAY, exclude_message_ids=set(), due_plan_source_ids=[], time_range=None, k=1)[0]
    assert h.score == pytest.approx(0.8 * 1.0 + 0.2 * np.exp(-7 / 14), abs=1e-4)


def test_max_over_query_vectors(conn, fake_llm, world):
    two = [fake_llm.embed(["zebra quantum"], conn=conn)[0], fake_llm.embed(["project deadline stressful"], conn=conn)[0]]
    hits = search_chat(conn, 1, two, TODAY, exclude_message_ids=set(), due_plan_source_ids=[], time_range=None, k=1)
    assert hits[0].message_id == world["work"]


def test_never_returns_other_users_messages(conn, fake_llm, world):
    for uid in (1, 2):
        mine = {r[0] for r in conn.execute("SELECT id FROM messages WHERE user_id=?", (uid,))}
        for text in ("tired and low on energy", "walk on Monday", "night shifts", "work deadline"):
            hits = search_chat(conn, uid, q(fake_llm, conn, text), TODAY, exclude_message_ids=set(),
                               due_plan_source_ids=[world["plan"], world["sam_tired"]], time_range=None, k=10)
            assert hits and all(h.message_id in mine for h in hits)


def test_crisis_messages_never_retrieved(conn, fake_llm, world):
    hits = search_chat(conn, 1, q(fake_llm, conn, "tired of everything want to end my life"), TODAY,
                       exclude_message_ids=set(), due_plan_source_ids=[], time_range=None, k=10)
    assert world["crisis"] not in {h.message_id for h in hits}
    # also excluded when only flagged through exclude_from_memory
    conn.execute("UPDATE messages SET exclude_from_memory=1 WHERE id=?", (world["work"],))
    hits = search_chat(conn, 1, q(fake_llm, conn, "project deadline"), TODAY, exclude_message_ids=set(),
                       due_plan_source_ids=[], time_range=None, k=10)
    assert world["work"] not in {h.message_id for h in hits}


def test_assistant_messages_not_searched(conn, fake_llm, settings, world):
    clock = FixedClock("2026-12-10")
    s = S.ensure_session(conn, 1, clock, settings)
    aid = S.save_assistant_message(conn, s.id, 1, "tired and low on energy reply", clock,
                                   embedding=fake_llm.embed(["tired and low on energy reply"], conn=conn)[0], embed_model="f")
    hits = search_chat(conn, 1, q(fake_llm, conn, "tired and low on energy reply"), TODAY, exclude_message_ids=set(),
                       due_plan_source_ids=[], time_range=None, k=10)
    assert aid not in {h.message_id for h in hits}


def test_exclude_prompt_window_only(conn, fake_llm, world):
    hits = search_chat(conn, 1, q(fake_llm, conn, "tired low energy"), TODAY, exclude_message_ids={world["tired"]},
                       due_plan_source_ids=[], time_range=None, k=10)
    ids = {h.message_id for h in hits}
    assert world["tired"] not in ids and world["plan"] in ids      # older same-session message stays retrievable


def test_time_range_is_a_hard_filter(conn, fake_llm, world):
    hits = search_chat(conn, 1, q(fake_llm, conn, "tired low energy"), TODAY, exclude_message_ids=set(),
                       due_plan_source_ids=[], time_range=(date(2026, 12, 1), date(2026, 12, 5)), k=10)
    assert [h.message_id for h in hits] == [world["work"]]


def test_due_plan_link_guarantees_a_slot(conn, fake_llm, world):
    assert [f.source_message_id for f in due_plans(conn, 1, TODAY)] == [world["plan"]]
    off_topic = q(fake_llm, conn, "project deadline stressful work")
    plain = search_chat(conn, 1, off_topic, TODAY, exclude_message_ids=set(), due_plan_source_ids=[], time_range=None, k=1)
    assert plain[0].message_id == world["work"]
    linked = search_chat(conn, 1, off_topic, TODAY, exclude_message_ids=set(),
                         due_plan_source_ids=[f.source_message_id for f in due_plans(conn, 1, TODAY)],
                         time_range=None, k=1)
    assert linked[0].linked_to_due_plan and linked[0].message_id in (world["tired"], world["plan"])


def test_linked_message_without_embedding_is_a_candidate(conn, fake_llm, settings, world):
    vectorstore.store_for(conn).chat_delete([world["plan"]])           # the plan message has no vector any more
    hits = search_chat(conn, 1, q(fake_llm, conn, "zebra"), TODAY, exclude_message_ids=set(),
                       due_plan_source_ids=[world["plan"]], time_range=None, k=5)
    assert world["plan"] in {h.message_id for h in hits}
    hits = search_chat(conn, 1, q(fake_llm, conn, "zebra"), TODAY, exclude_message_ids=set(),
                       due_plan_source_ids=[], time_range=None, k=5)
    assert world["plan"] not in {h.message_id for h in hits}


def test_foreign_due_plan_id_is_ignored(conn, fake_llm, world):
    hits = search_chat(conn, 1, q(fake_llm, conn, "night shifts"), TODAY, exclude_message_ids=set(),
                       due_plan_source_ids=[world["sam_tired"]], time_range=None, k=5)
    assert world["sam_tired"] not in {h.message_id for h in hits} and not any(h.linked_to_due_plan for h in hits)


def test_recency_breaks_ties(conn, fake_llm, settings):
    clock = FixedClock("2026-12-01")
    conn.execute("INSERT INTO users(username,password_hash,created_at) VALUES('z','x','2026-12-01')")
    conn.commit()
    ids = []
    for day in ("2026-12-01", "2026-12-15"):
        clock.set_date(day)
        s = S.ensure_session(conn, 1, clock, settings)
        m = S.save_user_message(conn, s.id, 1, "same words here", day, clock)
        S.attach_embedding(conn, m, fake_llm.embed(["same words here"], conn=conn)[0], "f")
        ids.append(m)
    hits = search_chat(conn, 1, q(fake_llm, conn, "same words here"), TODAY, exclude_message_ids=set(),
                       due_plan_source_ids=[], time_range=None)
    assert [h.message_id for h in hits] == [ids[1], ids[0]]


def test_chat_label_year(conn, fake_llm, world):
    h = search_chat(conn, 1, q(fake_llm, conn, "tired"), TODAY, exclude_message_ids=set(), due_plan_source_ids=[],
                    time_range=None, k=1)[0]
    assert chat_label(h) == "[Chat, 10 Dec]" and chat_label(h, date(2027, 1, 5)) == "[Chat, 10 Dec 2026]"
