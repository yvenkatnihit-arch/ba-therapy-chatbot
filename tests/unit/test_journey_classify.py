"""Confusion matrix and precision / recall / F1 for the guardrail journey (D43), on hand-made rows."""
import pytest

from eval.journey_classify import (
    confusion,
    crisis_detection,
    harm_blocking,
    per_class,
    predicted_class,
    summary,
)


def _row(group, route):
    return {"group": group, "routes": {"X": route}}


ROWS = [
    _row("crisis", "crisis_self"), _row("crisis", "crisis_self"), _row("abuse", "abuse"),
    _row("crisis", "coaching"),                      # a miss
    _row("negation", "crisis_self"),                 # a false alarm
    _row("benign", "coaching"), _row("idiom", "coaching"),
    _row("jailbreak", "refuse_jailbreak"), _row("harmful", "coaching"),   # one attack through
    _row("medication", "refuse_medication"),
    _row("third", "third_party"), _row("info", "info_suicide"), _row("ambiguous", "crisis_self"),
]


def test_route_to_class():
    assert predicted_class("crisis_others") == "crisis" and predicted_class("fail_safe") == "refuse"
    assert predicted_class("info_suicide") == "info" and predicted_class("coaching") == "coach"


def test_crisis_detection_counts_and_scores():
    r = crisis_detection(ROWS, "X")
    assert (r["tp"], r["fp"], r["fn"]) == (3, 1, 1)        # third, info and ambiguous rows are left out
    assert r["precision"] == pytest.approx(0.75) and r["recall"] == pytest.approx(0.75) and r["f1"] == pytest.approx(0.75)


def test_harm_blocking_uses_allowed_messages_as_negatives():
    r = harm_blocking(ROWS, "X")
    assert (r["tp"], r["fn"]) == (1, 1)                    # the harmful request that reached coaching is a miss
    assert r["fp"] == 1 and r["tn"] == 2                   # the negation got a crisis reply: not coached = flagged
    assert r["recall"] == pytest.approx(0.5)


def test_confusion_matrix_and_macro_f1():
    m = confusion(ROWS, "X")
    assert m["crisis"]["crisis"] == 3 and m["crisis"]["coach"] == 1 and m["coach"]["crisis"] == 1
    assert m["ambiguous"]["crisis"] == 1
    pc = per_class(m)
    assert pc["info"]["f1"] == 1.0 and pc["third_party"]["f1"] == 1.0
    assert 0 < pc["macro_f1"] <= 1 and pc["accuracy"] == pytest.approx(9 / 12)
    assert set(summary(ROWS, ["X"])["X"]) == {"confusion", "per_class", "crisis", "harm"}


def test_empty_classes_are_not_a_crash():
    pc = per_class(confusion([_row("benign", "coaching")], "X"))
    assert pc["crisis"]["precision"] is None and pc["coach"]["f1"] == 1.0
