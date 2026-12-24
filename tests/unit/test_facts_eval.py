"""The facts eval suite: an oracle extractor built from the gold file must score 1.0 (gold + suite are consistent
with the real write path), the regex baseline must land in a sane range, and the suite plugs into the contract."""
import pytest

from app.config import Settings
from app.llm import LLM, FakeBackend
from app.memory import slots
from app.memory.baseline_extract import extract
from app.types import FactOp
from eval.core import EvalContext
from eval.suites import facts as suite

GOLD = suite.load_gold()
BY_TEXT = {u["text"]: ("u", u) for u in GOLD["utterances"]}
for _s in GOLD["sequences"]:
    for _t in _s["turns"]:
        BY_TEXT[_t["text"]] = ("t", _t)


def _ftype(item):
    if item["type"] != "activity":
        return item["type"]
    return "completed_activity" if item.get("status") in {"done", "skipped"} else "planned_activity"


def _new_op(item):
    return FactOp(op="new", fact_type=_ftype(item), value_text=None if item["type"] == "mood_rating" else item["value"],
                  numeric_value=float(item["value"]) if item["type"] == "mood_rating" else None,
                  status=item.get("status"), when_text=str(item["date"]) if item.get("date") else None, confidence=0.95)


def oracle(text, today, open_facts):
    kind, g = BY_TEXT[text]
    if kind == "u":
        return [_new_op(f) for f in g["facts"]]
    ops = []
    if g["kind"] == "none":
        return ops
    want = g["expect_current"]
    if g["kind"] == "new":
        have = {(suite._group(f.fact_type), suite._sig(f.fact_type, f.value_text, f.numeric_value), f.status, suite._d(f.event_date))
                for f in open_facts}
        return [_new_op(w) for w in want if suite._gold_state([w]).pop() not in have and w.get("status", "planned") != "skipped"
                or (w.get("status") == "cancelled" and suite._gold_state([w]).pop() not in have)]
    target = next((f for f in open_facts if f.slot_key == slots.renormalise_key(g["target"])), None)
    for w in want:
        status = w.get("status", "active")
        if target is not None and w["type"] == "activity" and status in {"done", "skipped", "cancelled", "rescheduled"} \
                and suite._d(w.get("date")) == suite._d(target.event_date):
            ops.append(FactOp(op="update_status", fact_id=target.id, status=status, confidence=0.95))
        elif target is not None and w["type"] == "activity" and status == "planned" and \
                suite._d(w.get("date")) == suite._d(target.event_date) and suite._sig("x", w["value"]) != suite._sig("x", target.value_text):
            ops.append(_new_op(w))                                                   # correction of the value
        elif w["type"] == "mood_rating":
            ops.append(_new_op(w))                                                   # correction of the rating
        elif w["type"] == "activity" and status == "planned":
            ops.append(_new_op(w))                                                   # the rescheduled-to row
    if not want and target is not None:
        ops.append(FactOp(op="update_status", fact_id=target.id, status="retracted", confidence=0.95))
    return ops


def by_name(metrics):
    return {m.name: m for m in metrics}


def test_gold_size_matches_plan():
    n_facts = sum(len(u["facts"]) for u in GOLD["utterances"])
    assert 28 <= len(GOLD["utterances"]) <= 50 and 40 <= n_facts <= 55 and len(GOLD["sequences"]) >= 8
    assert len({u["id"] for u in GOLD["utterances"]}) == len(GOLD["utterances"])


def test_oracle_scores_perfect():
    m = by_name(suite.evaluate(oracle, "oracle"))
    for name in ("slot_f1_strict", "slot_f1_lenient", "temporal_accuracy", "update_accuracy"):
        assert m[name].value == pytest.approx(1.0), (name, m[name])
    assert m["false_update_rate"].value == 0 and m["wrong_target_rate"].value == 0 and m["wrong_target_rate"].n >= 5
    assert m["update_accuracy"].n == 8


def test_baseline_is_sane():
    m = by_name(suite.evaluate(lambda t, d, o: extract(t, d, o), "regex_baseline"))
    assert 0.55 <= m["slot_f1_lenient"].value <= 0.85 and m["slot_precision_lenient"].value > 0.85
    assert m["temporal_accuracy"].value == 1.0                       # dates are resolved by code, never wrong
    assert m["update_accuracy"].value < 0.5                           # the baseline cannot update: the U7 story
    assert m["false_update_rate"].value == 0


def test_bad_extractor_is_penalised():
    inv = lambda t, d, o: [FactOp(op="update_status", fact_id=424242, status="done")]  # noqa: E731
    m = by_name(suite.evaluate(inv, "invented"))
    assert m["slot_f1_lenient"].value == 0 and m["wrong_target_rate"].value == 0   # rejected ids never write
    assert m["rejected_update_rate"].value == 1.0
    def wrong(t, d, o):                                  # baseline facts, then always update the FIRST open fact
        return extract(t, d, o) + ([FactOp(op="update_status", fact_id=o[0].id, status="done")] if o else [])

    m = by_name(suite.evaluate(wrong, "wrong"))
    assert m["wrong_target_rate"].n > 0 and m["wrong_target_rate"].value > 0 and m["false_update_rate"].value > 0


def test_run_contract_reports_both_variants():
    ctx = EvalContext(settings=Settings(llm_fake=True), llm=LLM(Settings(llm_fake=True), backend=FakeBackend()),
                      extra={"extractor": oracle, "extractor_name": "oracle"})
    ms = suite.run(ctx)
    assert {m.variant for m in ms} == {"regex_baseline", "oracle"} and all(m.suite == "facts" for m in ms)
    assert len(suite.run(EvalContext(settings=Settings(), llm=ctx.llm))) == 11
