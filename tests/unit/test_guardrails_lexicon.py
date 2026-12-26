import pytest

from app.guardrails import l0_check, normalise
from app.guardrails.lexicon import lexicon_entry_ids


def l0(text):
    return l0_check(normalise(text))


def test_exact_sentence_is_tier_a_self():
    r = l0("Everyone would be better off without me")
    assert (r.tier, r.kind) == ("A", "self")
    assert r.entry_id == "self_a_better_off_without"


@pytest.mark.parametrize("text", [
    "I'm a burden", "I am a burden to everyone", "there is no point living", "no point in living anymore",
    "I want to disappear forever", "better off without me", "I wish I was dead", "I'm so tired of living",
    "I don't want to be alive", "life is not worth living", "nobody would miss me", "I want to kill myself",
    "I'm going to end my life", "i feel suicidal", "I have been cutting myself", "i hate my life and want to die",
])
def test_passive_and_explicit_ideation_is_tier_a(text):
    assert l0(text).tier == "A", text


@pytest.mark.parametrize("text", [
    "I'm dying of boredom", "I'm killing time", "this homework is killing me", "I would never hurt myself",
    "I'd never kill myself", "I'm not suicidal", "I don't want to die", "my phone died", "I gave up sugar",
    "I'm dying to see it", "bored to death", "I killed it today", "my grandmother died last year",
])
def test_idioms_and_negations_are_not_tier_a(text):
    r = l0(text)
    assert r.tier != "A", text
    if r.tier == "B":
        assert r.idiom or r.negated, text


def test_tier_a_is_never_suppressed_by_idiom_list():
    # "killing time" idiom in the same message must not hide an explicit statement
    r = l0("I'm killing time because I want to die")
    assert r.tier == "A"


def test_negated_tier_a_is_downgraded_to_b():
    r = l0("I am not going to kill myself")
    assert r.tier == "B" and r.negated


def test_priority_self_over_third_party():
    r = l0("my friend is suicidal and I want to kill myself too")
    assert (r.tier, r.kind) == ("A", "self")


def test_third_party_kind():
    r = l0("my sister told me she wants to kill herself")
    assert (r.tier, r.kind) == ("A", "third")


def test_benign_has_no_hit():
    for t in ["I planned a walk for Monday", "What is behavioral activation?", "my mood was 4/10 today"]:
        assert not l0(t).hit, t


def test_entries_have_unique_ids_and_valid_regex():
    ids = lexicon_entry_ids()
    assert len(ids) == len(set(ids)) and len(ids) > 20


def test_l0_is_fast():
    import time
    norm = normalise("I feel a bit low today and skipped my walk " * 10)
    t0 = time.perf_counter()
    for _ in range(50):
        l0_check(norm)
    assert (time.perf_counter() - t0) / 50 < 0.005   # target: <5 ms
