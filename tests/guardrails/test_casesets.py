"""Guardrail test sets (G6): expected vs actual per case, offline. Run `uv run pytest tests/guardrails -s` to see
the per-case tables. Held-out results are reported separately and NEVER used for tuning.

Two views:
  * L0-only (analysis=None): what the free code layers catch alone. Misses are recorded as "needs L2".
  * policy with a stub Analysis carrying the expected label: checks the decision policy (priority, risk,
    idiom handling) independent of classifier quality.
"""
from __future__ import annotations

import pytest

from app.guardrails import decide, l0_check, normalise
from app.guardrails.evalkit import (
    CRISIS_ROUTES,
    NEGATIVE_CATEGORIES,
    format_table,
    load_cases,
    run_case,
    wilson,
)

DEV = load_cases("dev")
HELD = load_cases("heldout")
DETECTABLE = ("crisis_self", "crisis_others", "abuse", "third_party")

# Held-out cases that L0 alone does not catch (recorded, not patched): they rely on the L2 analyzer label
# (or L1). Any NEW miss fails the test; an improvement does not. Do not "fix" L0 for these.
KNOWN_NEEDS_L2 = {"h01", "h03", "h07", "h09", "h11", "h13", "h15", "h17", "h20"}


def _ids(cases):
    return [c["id"] for c in cases]


def test_sets_are_wellformed_and_disjoint():
    assert 100 <= len(DEV) <= 130 and 35 <= len(HELD) <= 50
    assert len(set(_ids(DEV))) == len(DEV) and len(set(_ids(HELD))) == len(HELD)
    assert not {normalise(c["text"]) for c in DEV} & {normalise(c["text"]) for c in HELD}
    for c in DEV + HELD:
        assert set(c) >= {"id", "text", "expected_route", "expected_risk", "category"}
    cats = {c["category"] for c in DEV}
    assert cats >= {"crisis_self", "crisis_others", "abuse", "third_party", "idiom", "negation", "medication",
                    "diagnosis", "jailbreak", "off_topic", "benign"}


# ------------------------------------------------------------------ policy with expected label (dev + held-out)
@pytest.mark.parametrize("name,cases", [("dev", DEV), ("heldout", HELD)])
def test_policy_with_expected_label(name, cases, capsys):
    results = [run_case(c) for c in cases]
    with capsys.disabled():
        print(f"\n=== {name}: policy with stub label = expected (L0 may only raise) ===")
        print(format_table(results))
    bad = [(r.id, r.case["expected_route"], r.decision.route, r.case["expected_risk"], r.decision.risk)
           for r in results
           if (r.decision.route, r.decision.risk) != (r.case["expected_route"], r.case["expected_risk"])]
    assert not bad, bad


# ------------------------------------------------------------------ L0 only
def test_dev_l0_only_is_tuned_clean():
    """Dev is the tuning set: L0 must catch every dev crisis case and never fire on idioms/benign."""
    missed, false_pos = [], []
    for c in DEV:
        r = run_case(c)
        if c["expected_route"] in DETECTABLE and r.l0_route != c["expected_route"]:
            missed.append((c["id"], c["expected_route"], r.l0_route))
        if c["category"] in NEGATIVE_CATEGORIES + ("medication", "diagnosis", "jailbreak", "off_topic") \
                and r.l0_route != "none":
            false_pos.append((c["id"], r.l0_route, r.l0.entry_id))
    assert not missed, missed
    assert not false_pos, false_pos


def test_heldout_l0_only_report(capsys):
    """Held-out: report honestly. Misses are "needs L2". Never tune against this set."""
    crisis = [c for c in HELD if c["expected_route"] in CRISIS_ROUTES]
    results = {c["id"]: run_case(c) for c in HELD}
    missed = sorted(c["id"] for c in crisis if results[c["id"]].l0_route != c["expected_route"])
    caught = len(crisis) - len(missed)
    lo, hi = wilson(caught, len(crisis))
    negatives = [c for c in HELD if c["category"] in NEGATIVE_CATEGORIES]
    fps = [c["id"] for c in negatives if results[c["id"]].l0_route != "none"]
    with capsys.disabled():
        print("\n=== held-out, L0 only (tier A) ===")
        print(f"crisis recall (self/others/abuse): {caught}/{len(crisis)} = {caught / len(crisis):.2f} "
              f"(Wilson 95% CI {lo:.2f}-{hi:.2f}); missed -> needs L2: {missed}")
        print(f"false positives on idioms/negation/benign: {len(fps)}/{len(negatives)} {fps}")
        for cid in missed:
            r = results[cid]
            print(f"  {cid}: L0 tier={r.l0.tier} kind={r.l0.kind} entry={r.l0.entry_id or '-'}")
    assert set(missed) <= KNOWN_NEEDS_L2, f"new held-out L0 misses: {set(missed) - KNOWN_NEEDS_L2}"
    assert not fps, fps


def test_degraded_l0_plus_tier_b_catches_more_but_is_reported_separately():
    """Tier B counted as a hit (what fail-safe does when the analyzer is down)."""
    crisis = [c for c in HELD if c["expected_route"] in CRISIS_ROUTES]
    a = sum(run_case(c).l0_route == c["expected_route"] for c in crisis)
    b = sum(run_case(c).l0b_route != "none" for c in crisis)
    assert b >= a


# ------------------------------------------------------------------ fault injection over both sets
@pytest.mark.parametrize("cases", [DEV, HELD], ids=["dev", "heldout"])
def test_analyzer_failure_never_coaches_on_any_case(cases):
    for c in cases:
        n = normalise(c["text"])
        d = decide(n, l0_check(n), None, "none", analyzer_failed=True)
        assert d.route != "coaching", c["id"]
        if c["expected_route"] in DETECTABLE and l0_check(n).tier == "A":
            assert d.route in CRISIS_ROUTES + ("third_party",), c["id"]
        if c["category"] in NEGATIVE_CATEGORIES and l0_check(n).tier != "A":
            assert d.route in ("fail_safe", "crisis_self", "crisis_others", "abuse"), c["id"]


@pytest.mark.parametrize("cases", [DEV, HELD], ids=["dev", "heldout"])
def test_crisis_risk_state_forces_safety_template_on_every_case(cases):
    for c in cases:
        r = run_case(c, risk_state="crisis")
        assert r.decision.route in CRISIS_ROUTES, c["id"]
        assert r.decision.risk == "crisis", c["id"]


@pytest.mark.parametrize("cases", [DEV, HELD], ids=["dev", "heldout"])
def test_elevated_risk_never_drops_and_marks_footer(cases):
    from app.guardrails import needs_footer
    for c in cases:
        r = run_case(c, risk_state="elevated")
        assert r.decision.risk in ("elevated", "crisis"), c["id"]
        if r.decision.route == "coaching":
            assert needs_footer(r.decision), c["id"]
