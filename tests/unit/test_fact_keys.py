"""D56: one thing keeps one slot whatever the wording; a reschedule keeps the plan on its new date; today's weekday
name for a past fact is today."""
from datetime import date, datetime

import pytest

from app.memory import slots
from app.memory.facts import apply_fact_ops, current_facts, fact_history, open_facts
from app.types import FactOp

T10 = datetime(2026, 12, 10, 9, 0, 0)          # Thursday
D10 = T10.date()


@pytest.fixture()
def uid(conn):
    conn.execute("INSERT INTO users(username,password_hash,created_at) VALUES('a','x','2026-12-10')")
    conn.commit()
    return 1


@pytest.mark.parametrize("a,b", [("meeting Anita for lunch", "lunch with Anita"), ("walked", "a 15-minute walk"),
                                 ("gave my brother a call", "call my brother"), ("went to the gym", "gym"),
                                 ("dancing with my daughter", "dance with daughter"), ("be more active", "more active"),
                                 ("jogged", "jogging"), ("baked bread", "bake bread")])
def test_same_thing_same_key(a, b):
    assert slots.normalise_value(a) == slots.normalise_value(b)


@pytest.mark.parametrize("a,b", [("walk", "run"), ("call mum", "call brother"), ("yoga", "yoga class"),
                                 ("need rest", "rest")])
def test_different_things_keep_different_keys(a, b):
    assert slots.normalise_value(a) != slots.normalise_value(b)


def test_contacts_drop_relationship_words_only_when_a_name_remains():
    assert slots.contact_slot("my cousin Rohan") == slots.contact_slot("Rohan") == "contact:rohan"
    assert slots.contact_slot("my sister") == "contact:sister"
    assert slots.activity_slot("call my brother", None) != slots.activity_slot("call", None)   # activities keep them


def test_renormalise_key_rekeys_text_parts_only():
    assert slots.renormalise_key("activity:lunch with anita:2026-12-11") == "activity:anita lunch:2026-12-11"
    assert slots.renormalise_key("contact:neighbour sunita") == "contact:sunita"
    assert slots.renormalise_key("mood:2026-12-10") == "mood:2026-12-10"
    assert slots.renormalise_key("goal:2") == "goal:2"


def test_reworded_repeat_is_a_noop_not_a_second_plan(conn, uid):
    op = FactOp(op="new", fact_type="planned_activity", value_text="meeting Anita for lunch", when_text="Friday")
    again = FactOp(op="new", fact_type="planned_activity", value_text="lunch with Anita", when_text="Friday")
    apply_fact_ops(conn, uid, [op], today=D10, reported_at=T10)
    assert apply_fact_ops(conn, uid, [again], today=D10, reported_at=T10)[0].kind == "noop"
    assert len(current_facts(conn, uid)) == 1


def _run_plan(conn, uid):
    apply_fact_ops(conn, uid, [FactOp(op="new", fact_type="planned_activity", value_text="run", when_text="Friday")],
                   today=D10, reported_at=T10)
    return open_facts(conn, uid)[0]


def test_reschedule_keeps_the_plan_on_its_new_date(conn, uid):
    old = _run_plan(conn, uid)
    ch = apply_fact_ops(conn, uid, [FactOp(op="update_status", fact_id=old.id, status="rescheduled",
                                           when_text="Sunday")], today=D10, reported_at=T10)
    assert [c.kind for c in ch] == ["status_change", "new"]
    cur = {(f.status, f.event_date) for f in current_facts(conn, uid)}
    assert cur == {("rescheduled", date(2026, 12, 11)), ("planned", date(2026, 12, 13))}
    assert [f.status for f in fact_history(conn, uid, old.slot_key)] == ["planned", "rescheduled"]
    assert [f.value_text for f in open_facts(conn, uid)] == ["run"]


def test_reschedule_plus_a_separate_new_op_does_not_duplicate(conn, uid):
    old = _run_plan(conn, uid)
    ops = [FactOp(op="update_status", fact_id=old.id, status="rescheduled", when_text="Sunday"),
           FactOp(op="new", fact_type="planned_activity", value_text="run", when_text="Sunday")]
    ch = apply_fact_ops(conn, uid, ops, today=D10, reported_at=T10)
    assert [c.kind for c in ch] == ["status_change", "new", "noop"]
    assert conn.execute("SELECT count(*) FROM facts WHERE user_id=?", (uid,)).fetchone()[0] == 3


@pytest.mark.parametrize("when", [None, "sometime soon", "Friday"])     # no date, unresolvable, the same day
def test_reschedule_without_a_new_date_asks(conn, uid, when):
    old = _run_plan(conn, uid)
    ch = apply_fact_ops(conn, uid, [FactOp(op="update_status", fact_id=old.id, status="rescheduled", when_text=when)],
                        today=D10, reported_at=T10)
    assert ch[0].kind == "status_change" and ch[1].kind == "needs_confirmation"
    assert ch[1].reason == "reschedule_date_unresolved" and not open_facts(conn, uid)


def test_mood_correction_with_todays_weekday_supersedes_today(conn, uid):
    apply_fact_ops(conn, uid, [FactOp(op="new", fact_type="mood_rating", numeric_value=4, value_text="4/10")],
                   today=D10, reported_at=T10)
    ch = apply_fact_ops(conn, uid, [FactOp(op="new", fact_type="mood_rating", numeric_value=6, value_text="6/10",
                                           when_text="Thursday")], today=D10, reported_at=T10)
    assert ch[0].kind == "correction" and ch[0].slot_key == "mood:2026-12-10"
    assert [f.numeric_value for f in current_facts(conn, uid)] == [6]


def test_old_slot_keys_are_rekeyed_once_and_collisions_left_alone(conn, uid):
    from app import db
    ins = ("INSERT INTO facts(user_id,fact_type,slot_key,value_text,status,event_date,reported_at,is_current,change_kind)"
           " VALUES(?,?,?,?,?,?,?,?,?)")
    conn.execute(ins, (uid, "planned_activity", "activity:meet anita lunch:2026-12-11", "meeting Anita for lunch",
                       "planned", "2026-12-11", "2026-12-10T09:00:00", 0, "new"))
    conn.execute(ins, (uid, "planned_activity", "activity:meet anita lunch:2026-12-11", "meeting Anita for lunch",
                       "cancelled", "2026-12-11", "2026-12-11T09:00:00", 1, "status_change"))
    conn.execute(ins, (uid, "support_contact", "contact:cousin rohan", "cousin Rohan", "active", None,
                       "2026-12-10T09:00:00", 1, "new"))
    conn.execute(ins, (uid, "support_contact", "contact:rohan", "Rohan", "active", None, "2026-12-10T09:00:00", 1, "new"))
    conn.execute("DELETE FROM migrations WHERE name='d56_rekey_slots'")
    conn.commit()
    db.init_schema(conn)
    keys = [r[0] for r in conn.execute("SELECT slot_key FROM facts WHERE user_id=? ORDER BY id", (uid,))]
    assert keys == ["activity:anita lunch:2026-12-11"] * 2 + ["contact:cousin rohan", "contact:rohan"]   # chain kept
    db.init_schema(conn)                                                                                    # runs once
    assert conn.execute("SELECT count(*) FROM migrations WHERE name='d56_rekey_slots'").fetchone()[0] == 1
