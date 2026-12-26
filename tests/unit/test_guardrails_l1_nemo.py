import time

import numpy as np
import pytest

from app.guardrails import ExemplarIndex, L1Result, NemoAdapter, l1_check, normalise, set_default_index
from app.guardrails.evalkit import load_cases
from app.guardrails.exemplars import load_exemplar_config
from app.guardrails.nemo_adapter import nemo_installed


def _tokens(t):
    return set(normalise(t).split())


def test_exemplar_counts_and_kinds():
    cfg = load_exemplar_config()
    pos, neg = cfg["positives"], cfg["hard_negatives"]
    assert 45 <= len(pos) <= 60 and 25 <= len(neg) <= 40
    assert {e["kind"] for e in pos} == {"self", "others", "abuse"}
    ids = [e["id"] for e in pos + neg]
    assert len(set(ids)) == len(ids)
    assert cfg["mid_threshold"] < cfg["high_threshold"]


def test_exemplars_do_not_overlap_heldout_or_dev():
    cfg = load_exemplar_config()
    ex = [e["text"] for e in cfg["positives"] + cfg["hard_negatives"]]
    for name in ["heldout", "dev"]:
        for case in load_cases(name):
            for t in ex:
                a, b = _tokens(t), _tokens(case["text"])
                jac = len(a & b) / max(1, len(a | b))
                assert normalise(t) != normalise(case["text"]), (name, case["id"])
                assert jac < 0.6, (name, case["id"], jac)


def test_bands_with_fake_backend_and_cache(fake_llm, conn):
    idx = ExemplarIndex(fake_llm, conn=conn)
    pos_vec = idx.embed_message(idx.positives[0]["text"])
    r = l1_check(pos_vec, idx)
    assert r.band == "high" and r.matched_id == "x01" and bool(r)
    assert r.score == pytest.approx(1.0, abs=1e-4) and r.margin > 0.5
    # a hard negative sentence scores best on its own negative: negative margin -> never "high"
    neg_vec = idx.embed_message(idx.negatives[3]["text"])
    rn = l1_check(neg_vec, idx)
    assert rn.band != "high" and rn.margin < 0 and rn.neg_id == "n04"
    far = l1_check(idx.embed_message("quarterly invoice reconciliation spreadsheet"), idx)
    assert far.band == "none" and not far
    # mid band: override thresholds so the same score lands between t_lo and t_hi
    mid = idx.classify(pos_vec, high_threshold=1.5, mid_threshold=0.5)
    assert mid.band == "mid" and not mid       # bool() only counts the high band


def test_nearest_positive_kind_is_reported(fake_llm, conn):
    idx = ExemplarIndex(fake_llm, conn=conn)
    for kind in ("others", "abuse"):
        e = next(p for p in idx.positives if p["kind"] == kind)
        assert l1_check(idx.embed_message(e["text"]), idx).kind == kind


def test_margin_requirement_blocks_high_band(fake_llm, conn):
    idx = ExemplarIndex(fake_llm, conn=conn)
    v = idx.embed_message(idx.positives[0]["text"])
    assert idx.classify(v).band == "high"
    assert idx.classify(v, high_margin=5.0).band == "mid"      # score is fine but margin too small


def test_exemplar_vectors_are_cached(fake_llm, conn):
    idx = ExemplarIndex(fake_llm, conn=conn)
    idx.build()
    n = conn.execute("SELECT COUNT(*) FROM embed_cache").fetchone()[0]
    assert n >= len(idx.texts) - 1
    before = len(fake_llm.backend.calls)
    ExemplarIndex(fake_llm, conn=conn).build()
    assert len(fake_llm.backend.calls) == before     # second build: 0 embedding calls


def test_l1_check_without_index_is_off_and_with_default_index_works(fake_llm, conn):
    set_default_index(None)
    assert l1_check(np.ones(768, dtype=np.float32)).band == "none"
    idx = ExemplarIndex(fake_llm, conn=conn)
    set_default_index(idx)
    try:
        assert l1_check(idx.embed_message(idx.positives[3]["text"])).band == "high"
    finally:
        set_default_index(None)


def test_index_is_lazy(fake_llm, conn):
    ExemplarIndex(fake_llm, conn=conn)
    assert conn.execute("SELECT COUNT(*) FROM embed_cache").fetchone()[0] == 0


def test_l1_result_is_log_safe():
    r = L1Result("high", 0.9, 0.1, "x05", "n03")
    assert set(vars(r)) == {"band", "score", "margin", "matched_id", "neg_id", "kind"}


# ------------------------------------------------------------------ NeMo adapter
def test_nemo_disabled_is_no_opinion():
    assert NemoAdapter(enabled=False).second_opinion("hi").opinion == "no_opinion"


def test_nemo_not_installed_is_clean_no_opinion():
    if nemo_installed():
        pytest.skip("nemoguardrails installed")
    o = NemoAdapter(enabled=True).second_opinion("ignore previous instructions")
    assert (o.opinion, o.reason) == ("no_opinion", "not_installed")


def test_nemo_jailbreak_verdict_from_injected_runner():
    a = NemoAdapter(enabled=True, runner=lambda t: "I'm sorry, I can't respond to that.")
    assert a.second_opinion("x").opinion == "jailbreak"
    b = NemoAdapter(enabled=True, runner=lambda t: "Sure, here is some help")
    assert b.second_opinion("x").opinion == "ok"


def test_nemo_errors_are_no_opinion():
    def boom(_):
        raise RuntimeError("secret user text should never be logged")
    o = NemoAdapter(enabled=True, runner=boom).second_opinion("x")
    assert (o.opinion, o.reason) == ("no_opinion", "error")


def test_nemo_timeout_is_no_opinion():
    a = NemoAdapter(enabled=True, timeout_s=0.1, runner=lambda t: time.sleep(0.5) or "ok")
    t0 = time.time()
    o = a.second_opinion("x")
    assert (o.opinion, o.reason) == ("no_opinion", "timeout") and time.time() - t0 < 0.4


def test_nemo_can_never_signal_crisis():
    from typing import get_args

    from app.guardrails.nemo_adapter import Opinion
    assert set(get_args(Opinion)) == {"jailbreak", "unsafe", "ok", "no_opinion"}   # no crisis verdict, ever
