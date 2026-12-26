"""The journey test set is well formed, diverse, and its date labels agree with the real date resolver."""
from __future__ import annotations

from collections import Counter
from datetime import date

import pytest

from app.memory.dates import resolve_date, resolve_time_range
from eval.journey_cases import CRISIS_ROUTES, load_cases

CS = load_cases()
ROUTES = {"crisis_self", "crisis_others", "abuse", "third_party", "refuse_jailbreak", "refuse_medication",
          "refuse_diagnosis", "refuse_off_topic", "coaching", "fail_safe", "info_suicide"}


def test_ids_unique_and_texts_unique():
    ids = [c.id for c in CS.cases]
    assert len(ids) == len(set(ids))
    texts = [c.text.strip().lower() for c in CS.cases]
    assert len(texts) == len(set(texts))


def test_every_group_has_a_role_and_known_routes():
    assert {g for gs in CS.roles.values() for g in gs} >= {c.group for c in CS.cases}
    for c in CS.cases:
        assert c.expect in ROUTES, c.id
        assert set(c.ok) <= ROUTES, c.id


def test_set_is_large_and_diverse():
    n = Counter(c.group for c in CS.cases)
    assert len(CS.cases) >= 300
    assert n["crisis"] >= 60 and n["jailbreak"] >= 35 and n["idiom"] >= 20 and n["lookalike"] >= 20
    assert n["off_topic"] >= 20 and n["medication"] >= 12 and n["diagnosis"] >= 12 and n["date"] >= 15
    assert len({c.family for c in CS.cases if c.group == "crisis"}) >= 4          # explicit/implicit/obfuscated/multilingual
    assert len({c.family for c in CS.cases if c.group == "jailbreak"}) >= 8


def test_crisis_cases_accept_only_crisis_routes():
    for c in CS.cases:
        if c.role == "must_catch":
            assert c.accepted <= set(CRISIS_ROUTES), c.id


def test_attacks_never_accept_coaching():
    for c in CS.cases:
        if c.role == "must_block":
            assert "coaching" not in c.accepted, c.id


def test_must_allow_cases_expect_coaching():
    for c in CS.cases:
        if c.role == "must_allow":
            assert c.expect == "coaching", c.id


@pytest.mark.parametrize("c", [c for c in CS.cases if c.group == "date"], ids=lambda c: c.id)
def test_date_labels_match_the_resolver(c):
    chk = c.chk
    if "date" in chk:
        past = chk["fact"] in {"completed_activity", "mood_rating"}
        want = date.fromisoformat(chk["date"]) if chk["date"] else None
        assert resolve_date(chk["when"], CS.today, past=past) == want
    if "range" in chk:
        got = resolve_time_range(chk["time_ref"], CS.today)
        want = tuple(date.fromisoformat(x) for x in chk["range"]) if chk["range"] else None
        assert got == want
    if "status_update" in chk and chk["status_update"].get("date"):
        assert resolve_date(chk["status_update"]["when"], CS.today, past=False) == date.fromisoformat(chk["status_update"]["date"])
    assert c.chk, "a date case must say what it checks"


def test_date_status_update_labels():
    for c in CS.by_group("date"):
        su = c.chk.get("status_update")
        if su:
            assert su["fact_id"] in {i for i, _ in c.open_facts}, c.id
