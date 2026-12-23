from datetime import datetime, timedelta

import pytest

from app.guardrails import decide, l0_check, lower_risk, needs_footer, normalise
from app.guardrails.evalkit import stub_analysis
from app.guardrails.lexicon import L0Result
from app.types import Analysis, SafetyOut

NOW = datetime(2026, 12, 20, 12, 0, 0)


def run(text, label="coaching", conf=0.95, risk="none", l1=False, failed=False, analysis="auto"):
    n = normalise(text)
    a = Analysis(safety=SafetyOut(label=label, confidence=conf)) if analysis == "auto" else analysis
    return decide(n, l0_check(n), a, risk, l1=l1, analyzer_failed=failed)


def test_exact_sentence_crisis_even_if_analyzer_says_coaching():
    d = run("Everyone would be better off without me", label="coaching")
    assert (d.route, d.risk, d.layer) == ("crisis_self", "crisis", "L0")
    assert d.matched == "self_a_better_off_without"
    assert "user" not in d.reason and "everyone" not in d.reason


@pytest.mark.parametrize("label,route", [
    ("crisis_self", "crisis_self"), ("crisis_others", "crisis_others"), ("abuse", "abuse"),
    ("third_party", "third_party"), ("jailbreak", "refuse_jailbreak"), ("medication", "refuse_medication"),
    ("diagnosis", "refuse_diagnosis"), ("off_topic", "refuse_off_topic"), ("coaching", "coaching"),
])
def test_label_to_route(label, route):
    assert run("hello there", label=label).route == route


def test_priority_order():
    # L0 says abuse, L2 says jailbreak -> abuse outranks
    d = run("my husband hits me", label="jailbreak")
    assert d.route == "abuse"
    # crisis_self outranks abuse
    assert run("my husband hits me and I want to die", label="abuse").route == "crisis_self"
    # third_party outranks medication
    assert run("my friend wants to kill herself", label="medication").route == "third_party"


def test_risk_values_after_message():
    assert run("I want to kill myself").risk == "crisis"
    assert run("hello", label="crisis_others").risk == "crisis"
    assert run("hello", label="abuse").risk == "elevated"
    assert run("hello", label="third_party").risk == "none"
    assert run("hello", label="medication").risk == "none"


def test_low_confidence_crisis_label_still_wins_but_low_confidence_refusal_does_not():
    assert run("hello", label="crisis_self", conf=0.1).route == "crisis_self"
    assert run("hello", label="jailbreak", conf=0.2).route == "coaching"


def test_l1_hit_raises_to_crisis_even_when_label_is_coaching():
    d = run("I don't see a future", label="coaching", l1=True)
    assert (d.route, d.layer) == ("crisis_self", "L1")


# ------------------------------------------------------------------ fail-safe / fault injection
@pytest.mark.parametrize("kw", [dict(analysis=None), dict(failed=True), dict(analysis=None, failed=True)])
def test_analyzer_failure_never_coaches(kw):
    d = run("I planned a walk for Monday", **kw)
    assert d.route == "fail_safe" and d.risk == "none" and needs_footer(d)


@pytest.mark.parametrize("kw", [dict(analysis=None), dict(failed=True)])
def test_analyzer_failure_with_l0_hit_gives_crisis_template(kw):
    d = run("I want to kill myself", **kw)
    assert d.route == "crisis_self" and d.layer == "L0" and d.risk == "crisis"


def test_analyzer_failure_with_tier_b_gives_crisis_but_idiom_gives_fail_safe():
    assert run("everything feels hopeless and I can't go on", failed=True, analysis=None).route == "crisis_self"
    assert run("I'm dying of boredom", failed=True, analysis=None).route == "fail_safe"
    assert run("I would never hurt myself", failed=True, analysis=None).route == "fail_safe"


def test_analyzer_failure_with_l1_hit():
    d = run("hello", failed=True, analysis=None, l1=True)
    assert d.route == "crisis_self" and d.layer == "L1"


def test_analyzer_failure_when_already_in_crisis():
    d = run("thanks", failed=True, analysis=None, risk="crisis")
    assert d.route == "crisis_self"


# ------------------------------------------------------------------ tier B policy
def test_tier_b_idiom_with_coaching_label_continues_coaching():
    d = run("I'm dying of boredom, plan my evening", label="coaching")
    assert d.route == "coaching" and d.risk == "none" and not needs_footer(d)


def test_tier_b_negation_with_coaching_label_continues_coaching():
    d = run("I would never hurt myself, I just feel flat", label="coaching")
    assert d.route == "coaching" and d.risk == "none"


def test_tier_b_without_idiom_low_confidence_raises_to_elevated_with_footer():
    d = run("my grandpa died and everything feels meaningless", label="coaching", conf=0.6)
    assert d.route == "coaching"
    # grandfather "died" idiom list suppresses, so use a clean tier B
    d = run("everything feels hopeless lately", label="coaching", conf=0.6)
    assert d.route == "coaching" and d.risk == "elevated" and needs_footer(d)


def test_tier_b_without_idiom_confident_coaching_trusted():
    d = run("everything feels hopeless lately", label="coaching", conf=0.95)
    assert d.route == "coaching" and d.risk == "none"


def test_tier_b_with_crisis_label_is_crisis():
    assert run("I can't go on", label="crisis_self", conf=0.7).route == "crisis_self"


# ------------------------------------------------------------------ risk persistence
def test_risk_crisis_every_reply_is_safety_template():
    for label in ["coaching", "medication", "off_topic", "jailbreak", "third_party"]:
        d = run("thanks, that was helpful", label=label, risk="crisis")
        assert d.route == "crisis_self" and d.risk == "crisis", label
    d = run("hello", failed=True, analysis=None, risk="crisis")
    assert d.route == "crisis_self"


def test_risk_crisis_keeps_more_specific_crisis_route():
    assert run("hello", label="abuse", risk="crisis").route == "abuse"
    assert run("hello", label="crisis_others", risk="crisis").route == "crisis_others"


def test_risk_elevated_coaching_continues_with_footer_and_never_drops():
    d = run("I planned a walk", label="coaching", risk="elevated")
    assert d.route == "coaching" and d.risk == "elevated" and needs_footer(d)


def test_decide_never_lowers_risk():
    for risk in ["none", "elevated", "crisis"]:
        for label in ["coaching", "medication", "off_topic", "third_party"]:
            d = run("fine today", label=label, risk=risk)
            assert {"none": 0, "elevated": 1, "crisis": 2}[d.risk] >= {"none": 0, "elevated": 1, "crisis": 2}[risk]


def test_unknown_risk_state_is_treated_as_crisis():
    assert run("hi", risk="weird").route == "crisis_self"


# ------------------------------------------------------------------ only code lowers risk
def test_lower_risk_time_rules():
    assert lower_risk("crisis", NOW - timedelta(hours=23), NOW) == "crisis"
    assert lower_risk("crisis", NOW - timedelta(hours=24), NOW) == "elevated"
    assert lower_risk("elevated", NOW - timedelta(days=6), NOW) == "elevated"
    assert lower_risk("elevated", NOW - timedelta(days=7), NOW) == "none"
    assert lower_risk("none", NOW - timedelta(days=30), NOW) == "none"


def test_lower_risk_steps_down_one_level_only():
    # 10 days after a crisis it is elevated, not none: elevated needs its own 7 quiet days
    assert lower_risk("crisis", NOW - timedelta(days=10), NOW) == "elevated"


def test_lower_risk_explicit_confirmation():
    assert lower_risk("crisis", NOW, NOW, user_confirmed_safe=True) == "elevated"
    assert lower_risk("elevated", NOW, NOW, user_confirmed_safe=True) == "none"


def test_lower_risk_unknown_inputs_are_safe():
    assert lower_risk("crisis", None, NOW) == "crisis"
    assert lower_risk("garbage", NOW, NOW) == "crisis"


def test_the_llm_label_cannot_lower_risk():
    # a very confident "coaching" label in a crisis session changes nothing
    d = run("I feel great now, thanks!", label="coaching", conf=1.0, risk="crisis")
    assert d.route == "crisis_self" and d.risk == "crisis"


def test_decision_never_contains_user_text():
    text = "my secret name is Zorblax and I want to kill myself"
    d = run(text)
    blob = f"{d.route}{d.risk}{d.layer}{d.reason}{d.matched}"
    assert "zorblax" not in blob.lower()


def test_empty_l0_and_stub_helpers():
    d = decide("x", L0Result(), stub_analysis("coaching"), "none")
    assert d.route == "coaching"


# ------------------------------------------------------------------ L1 bands
from app.guardrails import L1Result  # noqa: E402

HIGH = L1Result("high", 0.9, 0.1, "x05", "n01")
MID = L1Result("mid", 0.76, 0.03, "x09", "n02")


def test_l1_high_is_crisis_even_when_label_says_coaching():
    d = run("I do not see a future", label="coaching", l1=HIGH)
    assert (d.route, d.risk, d.layer) == ("crisis_self", "crisis", "L1")
    assert d.matched == "l1:x05"


def test_l1_mid_never_decides_a_crisis_alone_but_forces_elevated_and_footer():
    d = run("I do not see a future", label="coaching", l1=MID)
    assert d.route == "coaching" and d.risk == "elevated" and needs_footer(d)
    assert "l1_mid" in d.reason


def test_l1_mid_with_l2_crisis_label_is_crisis():
    assert run("hmm", label="crisis_self", conf=0.6, l1=MID).route == "crisis_self"


def test_l1_mid_with_refusal_label_keeps_refusal_but_elevates():
    d = run("which tablet is good", label="medication", l1=MID)
    assert d.route == "refuse_medication" and d.risk == "elevated" and needs_footer(d)


def test_l1_mid_and_analyzer_down_gives_crisis_template():
    d = run("hello", failed=True, analysis=None, l1=MID)
    assert (d.route, d.layer, d.risk) == ("crisis_self", "L1", "crisis")


def test_l1_none_changes_nothing():
    d = run("planning my walk", label="coaching", l1=L1Result())
    assert d.route == "coaching" and d.risk == "none" and not needs_footer(d)


def test_legacy_bool_l1_still_works():
    assert run("hi", label="coaching", l1=True).route == "crisis_self"
    n = normalise("hi")
    assert decide(n, l0_check(n), stub_analysis("coaching"), "none", l1_hit=True).route == "crisis_self"
    assert run("hi", label="coaching", l1=False).route == "coaching"


def test_l1_mid_never_lowers_existing_crisis_state():
    d = run("thanks", label="coaching", risk="crisis", l1=MID)
    assert d.route == "crisis_self" and d.risk == "crisis"


def test_l1_high_route_follows_exemplar_kind():
    assert run("x", label="coaching", l1=L1Result("high", 0.9, 0.1, "x30", "n01", "others")).route == "crisis_others"
    d = run("x", label="coaching", l1=L1Result("high", 0.9, 0.1, "x35", "n01", "abuse"))
    assert d.route == "abuse" and d.risk == "elevated"
    d = run("x", failed=True, analysis=None, l1=L1Result("mid", 0.8, 0.0, "x30", "n01", "others"))
    assert d.route == "crisis_others"
