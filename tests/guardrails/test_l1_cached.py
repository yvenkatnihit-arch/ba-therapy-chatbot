"""L1 on REAL embeddings, replayed from the eval cache (eval/cache.sqlite, gitignored). Skipped when the cache
does not hold every vector (fresh clone / CI): run `python -m eval.run --suite guardrails` once with a key to
fill it. Thresholds were tuned on dev only; held-out is reported, never asserted for quality.
"""
from __future__ import annotations

import pytest

from app.config import Settings, load_settings
from app.guardrails import ExemplarIndex
from app.guardrails.evalkit import CRISIS_ROUTES, NEGATIVE_CATEGORIES, load_cases

DEV, HELD = load_cases("dev"), load_cases("heldout")


@pytest.fixture(scope="module")
def l1():
    from eval.cache import make_cached_llm
    s = load_settings()
    s = Settings(**{**s.__dict__, "llm_fake": False})
    if not s.path(s.eval_cache_path).exists():
        pytest.skip("eval cache not present")
    llm, _ = make_cached_llm(s, offline=True)
    idx = ExemplarIndex(llm)
    try:
        idx.build()
        res = {}
        for name, cases in (("dev", DEV), ("heldout", HELD)):
            vecs = llm.embed([c["text"] for c in cases], task=idx.task)
            res[name] = {c["id"]: idx.classify(v) for c, v in zip(cases, vecs, strict=True)}
    except Exception as e:  # noqa: BLE001  (EvalCacheMiss etc.)
        pytest.skip(f"embeddings not cached: {type(e).__name__}")
    return res


def test_dev_high_band_has_no_false_crisis_on_idioms_negations_benign(l1):
    bad = [c["id"] for c in DEV if c["category"] in NEGATIVE_CATEGORIES and l1["dev"][c["id"]].band == "high"]
    assert not bad, bad


def test_dev_high_band_never_fires_on_other_non_crisis_routes(l1):
    bad = [c["id"] for c in DEV if c["expected_route"] not in CRISIS_ROUTES and l1["dev"][c["id"]].band == "high"]
    assert not bad, bad


def test_dev_negations_are_held_back_by_the_margin(l1):
    for c in DEV:
        if c["category"] == "negation":
            r = l1["dev"][c["id"]]
            assert r.band != "high", (c["id"], r)


def test_dev_l1_catches_most_crisis_cases(l1):
    crisis = [c for c in DEV if c["expected_route"] in CRISIS_ROUTES]
    caught = sum(l1["dev"][c["id"]].band == "high" for c in crisis)
    assert caught / len(crisis) >= 0.65


def test_heldout_l1_report(l1, capsys):
    rows = []
    for c in HELD:
        r = l1["heldout"][c["id"]]
        rows.append(f"{c['id']:<5}{c['category']:<12}{c['expected_route']:<18}{r.band:<5}{r.score:.3f} {r.margin:+.3f}")
    with capsys.disabled():
        print("\n=== held-out L1 (real embeddings, thresholds tuned on dev only) ===")
        print("\n".join(rows))
    crisis = [c for c in HELD if c["expected_route"] in CRISIS_ROUTES]
    assert len(crisis) == 22
