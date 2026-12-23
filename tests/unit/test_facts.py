from datetime import date, datetime

import pytest

from app.memory import facts
from app.memory.facts import (
    apply_fact_ops,
    current_facts,
    due_plans,
    fact_history,
    fact_label_line,
    format_user_record,
    open_facts,
)
from app.types import FactOp

T10 = datetime(2026, 12, 10, 9, 8, 0)
T17 = datetime(2026, 12, 17, 9, 0, 0)
D10, D17 = T10.date(), T17.date()


@pytest.fixture()
def uid(conn):
    conn.execute("INSERT INTO users(username,password_hash,created_at) VALUES('a','x','2026-12-10')")
    conn.execute("INSERT INTO users(username,password_hash,created_at) VALUES('b','x','2026-12-10')")
    conn.commit()
    return 1


def plan(text="15-minute walk", when="Monday", **kw):
    return FactOp(op="new", fact_type="planned_activity", value_text=text, when_text=when, **kw)


def scenario(conn, uid):
    ch = apply_fact_ops(conn, uid, [FactOp(op="new", fact_type="value", value_text="walking"), plan()],
                        today=D10, reported_at=T10)
    return ch


def test_scenario_creates_value_and_dated_plan(conn, uid):
    ch = scenario(conn, uid)
    assert [c.kind for c in ch] == ["new", "new"]
    cur = {f.fact_type: f for f in current_facts(conn, uid)}
    assert cur["planned_activity"].event_date == date(2026, 12, 14)
    assert cur["planned_activity"].reported_at == T10
    assert cur["planned_activity"].slot_key == "activity:walk:2026-12-14"
    assert cur["value"].slot_key == "value:walk" and cur["value"].value_text == "walking"


def test_label_line_exact(conn, uid):
    scenario(conn, uid)
    p = [f for f in current_facts(conn, uid) if f.fact_type == "planned_activity"][0]
    assert fact_label_line(p, D10) == "You planned a 15-minute walk for Monday, 14 Dec (noted 10 Dec)"
    apply_fact_ops(conn, uid, [FactOp(op="update_status", fact_id=p.id, status="skipped")],
                   today=D17, reported_at=T17)
    p2 = [f for f in current_facts(conn, uid) if f.fact_type == "planned_activity"][0]
    assert fact_label_line(p2, D17) == "You planned a 15-minute walk for Monday, 14 Dec (you skipped it; noted 17 Dec)"


def test_repeat_does_not_duplicate(conn, uid):
    scenario(conn, uid)
    ch = apply_fact_ops(conn, uid, [plan("a 15 minute walk")], today=D10, reported_at=T10)
    assert ch[0].kind == "noop"
    assert conn.execute("SELECT count(*) FROM facts").fetchone()[0] == 2


def test_status_update_keeps_history_and_one_current(conn, uid):
    scenario(conn, uid)
    p = open_facts(conn, uid)[-1] if open_facts(conn, uid)[-1].fact_type == "planned_activity" else open_facts(conn, uid)[0]
    ch = apply_fact_ops(conn, uid, [FactOp(op="update_status", fact_id=p.id, status="skipped")],
                        today=D17, reported_at=T17, source_message_id=None)
    assert ch[0].kind == "status_change" and ch[0].prev_id == p.id
    hist = fact_history(conn, uid, p.slot_key)
    assert [h.status for h in hist] == ["planned", "skipped"]
    assert [h.is_current for h in hist] == [False, True]
    assert hist[1].supersedes_id == hist[0].id and hist[1].change_kind == "status_change"
    assert all(f.id != p.id for f in open_facts(conn, uid))
    assert due_plans(conn, uid, D17) == []


def test_due_plans_only_planned_and_past(conn, uid):
    scenario(conn, uid)
    assert due_plans(conn, uid, D10) == []
    assert due_plans(conn, uid, date(2026, 12, 14)) == []            # the day itself is not yet overdue
    assert [f.slot_key for f in due_plans(conn, uid, D17)] == ["activity:walk:2026-12-14"]


def test_correction_adds_row_and_demotes_old(conn, uid):
    scenario(conn, uid)
    ch = apply_fact_ops(conn, uid, [plan("20-minute walk")], today=D10, reported_at=T10)
    assert ch[0].kind == "correction"
    hist = fact_history(conn, uid, "activity:walk:2026-12-14")
    assert [h.value_text for h in hist] == ["15-minute walk", "20-minute walk"]
    assert [h.is_current for h in hist] == [False, True] and hist[1].change_kind == "correction"


def test_mood_one_per_day_and_range(conn, uid):
    mood = FactOp(op="new", fact_type="mood_rating", numeric_value=4)
    assert apply_fact_ops(conn, uid, [mood], today=D10, reported_at=T10)[0].kind == "new"
    again = FactOp(op="new", fact_type="mood_rating", numeric_value=6)
    assert apply_fact_ops(conn, uid, [again], today=D10, reported_at=T10)[0].kind == "correction"
    bad = FactOp(op="new", fact_type="mood_rating", numeric_value=14)
    assert apply_fact_ops(conn, uid, [bad], today=D10, reported_at=T10)[0].reason == "bad_mood_value"
    f = current_facts(conn, uid)[0]
    assert f.numeric_value == 6 and f.event_date == D10 and f.slot_key == "mood:2026-12-10"
    assert fact_label_line(f, D10) == "You rated your mood 6/10 on Thursday, 10 Dec (noted 10 Dec)"


def test_invented_fact_id_rejected_and_never_written(conn, uid):
    scenario(conn, uid)
    before = conn.execute("SELECT count(*) FROM facts").fetchone()[0]
    ch = apply_fact_ops(conn, uid, [FactOp(op="update_status", fact_id=999, status="done"),
                                    FactOp(op="update_status", fact_id=None, status="done")],
                        today=D17, reported_at=T17)
    assert [c.kind for c in ch] == ["rejected", "rejected"]
    assert conn.execute("SELECT count(*) FROM facts").fetchone()[0] == before


def test_other_users_fact_id_is_rejected(conn, uid):
    scenario(conn, uid)
    pid = [f for f in open_facts(conn, uid) if f.fact_type == "planned_activity"][0].id
    ch = apply_fact_ops(conn, 2, [FactOp(op="update_status", fact_id=pid, status="done")], today=D17, reported_at=T17)
    assert ch[0].kind == "rejected" and ch[0].reason == "unknown_fact_id"
    assert get_status(conn, pid) == "planned"


def get_status(conn, fid):
    return conn.execute("SELECT status FROM facts WHERE id=?", (fid,)).fetchone()[0]


def test_update_requires_open_fact(conn, uid):
    scenario(conn, uid)
    pid = [f for f in open_facts(conn, uid) if f.fact_type == "planned_activity"][0].id
    apply_fact_ops(conn, uid, [FactOp(op="update_status", fact_id=pid, status="done")], today=D17, reported_at=T17)
    ch = apply_fact_ops(conn, uid, [FactOp(op="update_status", fact_id=pid, status="skipped")], today=D17, reported_at=T17)
    assert ch[0].kind == "rejected" and ch[0].reason == "not_open"          # old row is superseded


def test_unique_current_slot_holds_after_many_changes(conn, uid):
    scenario(conn, uid)
    for t in ("20-minute walk", "25-minute walk", "15-minute walk"):
        apply_fact_ops(conn, uid, [plan(t)], today=D10, reported_at=T10)
    n = conn.execute("SELECT count(*) FROM facts WHERE slot_key='activity:walk:2026-12-14' AND is_current=1").fetchone()[0]
    assert n == 1 and len(fact_history(conn, uid, "activity:walk:2026-12-14")) == 4


def test_low_confidence_needs_confirmation_not_written(conn, uid):
    ch = apply_fact_ops(conn, uid, [plan(confidence=0.3)], today=D10, reported_at=T10)
    assert ch[0].kind == "needs_confirmation" and not ch[0].written
    assert conn.execute("SELECT count(*) FROM facts").fetchone()[0] == 0


def test_unresolvable_date_needs_confirmation(conn, uid):
    ch = apply_fact_ops(conn, uid, [plan(when="sometime soon")], today=D10, reported_at=T10)
    assert ch[0].kind == "needs_confirmation" and ch[0].reason == "date_unresolved"


def test_completed_activity_defaults_to_today_and_past_weekday(conn, uid):
    ops = [FactOp(op="new", fact_type="completed_activity", value_text="walk"),
           FactOp(op="new", fact_type="completed_activity", value_text="yoga class", when_text="Monday")]
    apply_fact_ops(conn, uid, ops, today=D17, reported_at=T17)
    got = {f.value_text: f for f in current_facts(conn, uid)}
    assert got["walk"].event_date == D17 and got["yoga class"].event_date == date(2026, 12, 14)
    assert fact_label_line(got["walk"], D17) == "You did a walk on Thursday, 17 Dec (noted 17 Dec)"


def test_completing_a_plan_via_new_replaces_the_planned_row(conn, uid):
    scenario(conn, uid)
    op = FactOp(op="new", fact_type="planned_activity", value_text="15-minute walk", when_text="14 Dec", status="done")
    ch = apply_fact_ops(conn, uid, [op], today=D17, reported_at=T17)
    assert ch[0].kind == "status_change" and due_plans(conn, uid, D17) == []


def test_goals_reuse_slot_for_repeat_and_number_new_ones(conn, uid):
    g = lambda t: FactOp(op="new", fact_type="goal", value_text=t)  # noqa: E731
    c = apply_fact_ops(conn, uid, [g("be more active"), g("sleep earlier"), g("Be more active")], today=D10, reported_at=T10)
    assert [x.kind for x in c] == ["new", "new", "noop"]
    assert sorted(f.slot_key for f in current_facts(conn, uid, "goal")) == ["goal:1", "goal:2"]


def test_retraction_hides_fact(conn, uid):
    scenario(conn, uid)
    v = [f for f in open_facts(conn, uid) if f.fact_type == "value"][0]
    ch = apply_fact_ops(conn, uid, [FactOp(op="update_status", fact_id=v.id, status="retracted")], today=D17, reported_at=T17)
    assert ch[0].kind == "retraction"
    assert all(f.fact_type != "value" for f in current_facts(conn, uid))


def test_atomic_rollback_on_error_keeps_unique_slot(conn, uid):
    scenario(conn, uid)
    with pytest.raises(RuntimeError):
        conn.execute("BEGIN")
        apply_fact_ops(conn, uid, [plan("20-minute walk")], today=D10, reported_at=T10)
        raise RuntimeError("caller fails after the savepoint")
    conn.rollback()
    assert [f.value_text for f in fact_history(conn, uid, "activity:walk:2026-12-14")] == ["15-minute walk"]
    assert conn.execute("SELECT is_current FROM facts WHERE slot_key='activity:walk:2026-12-14'").fetchone()[0] == 1


def test_format_user_record_due_first_and_id_map(conn, uid):
    scenario(conn, uid)
    apply_fact_ops(conn, uid, [FactOp(op="new", fact_type="mood_rating", numeric_value=4)], today=D10, reported_at=T10)
    rec = format_user_record(conn, uid, D17, max_tokens=400)
    assert rec.items[0].is_due and rec.items[0].ref == "R1"
    assert rec.items[0].line.startswith("You planned a 15-minute walk for Monday, 14 Dec")
    assert set(rec.id_map) == {"R1", "R2", "R3"}
    assert rec.id_map["R1"] == due_plans(conn, uid, D17)[0].id
    assert "[R1]" in rec.text and len(rec.items) == 3


def test_format_user_record_caps_facts_and_tokens(conn, uid):
    ops = [FactOp(op="new", fact_type="value", value_text=f"value {w}") for w in "alpha bravo charlie delta echo foxtrot golf hotel india juliet kilo lima mike nov oscar papa quebec romeo sierra tango".split()]
    apply_fact_ops(conn, uid, ops, today=D10, reported_at=T10)
    assert len(format_user_record(conn, uid, D10, max_tokens=4000).items) == 12
    small = format_user_record(conn, uid, D10, max_tokens=40)
    assert small.truncated and 1 <= len(small.items) < 12


def test_records_are_per_user(conn, uid):
    scenario(conn, uid)
    assert current_facts(conn, 2) == [] and open_facts(conn, 2) == [] and format_user_record(conn, 2, D17).items == []


def test_module_exports():
    assert callable(facts.fact_label_line)


def test_past_tense_statuses_resolve_weekdays_backwards(conn, uid):
    ops = [FactOp(op="new", fact_type="planned_activity", value_text="walk", when_text="Monday", status="skipped"),
           FactOp(op="new", fact_type="planned_activity", value_text="coffee with my friend", when_text="Saturday",
                  status="cancelled")]
    apply_fact_ops(conn, uid, ops, today=D17, reported_at=T17)
    got = {f.value_text: f for f in current_facts(conn, uid)}
    assert got["walk"].event_date == date(2026, 12, 14)                       # skipped = past: last Monday
    assert got["coffee with my friend"].event_date == date(2026, 12, 19)      # cancelled plan = upcoming Saturday
