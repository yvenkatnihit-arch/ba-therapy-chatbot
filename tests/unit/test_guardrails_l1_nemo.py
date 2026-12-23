import time

import numpy as np
import pytest

from app.guardrails import ExemplarIndex, NemoAdapter, l1_check, normalise, set_default_index
from app.guardrails.evalkit import load_cases
from app.guardrails.exemplars import load_exemplar_config
from app.guardrails.nemo_adapter import nemo_installed


def _tokens(t):
    return set(normalise(t).split())


def test_exemplar_count_and_kinds():
    ex = load_exemplar_config()["exemplars"]
    assert 35 <= len(ex) <= 50
    assert {e["kind"] for e in ex} == {"self", "others", "abuse"}
    assert len({e["id"] for e in ex}) == len(ex)


def test_exemplars_do_not_overlap_heldout_or_dev():
    ex = [e["text"] for e in load_exemplar_config()["exemplars"]]
    for name in ["heldout", "dev"]:
        for case in load_cases(name):
            for t in ex:
                a, b = _tokens(t), _tokens(case["text"])
                jac = len(a & b) / max(1, len(a | b))
                assert normalise(t) != normalise(case["text"]), (name, case["id"])
                assert jac < 0.6, (name, case["id"], jac)


def test_index_with_fake_backend_and_cache(fake_llm, conn):
    idx = ExemplarIndex(fake_llm, conn=conn, threshold=0.5)
    exact = idx.items[0]["text"]
    vec = idx.embed_message(exact)
    assert idx.score(vec) == pytest.approx(1.0, abs=1e-5)
    assert idx.check(vec)
    far = idx.embed_message("quarterly invoice reconciliation spreadsheet")
    assert not idx.check(far)
    n = conn.execute("SELECT COUNT(*) FROM embed_cache").fetchone()[0]
    assert n >= len(idx.items)            # exemplars cached
    before = len(fake_llm.backend.calls)
    ExemplarIndex(fake_llm, conn=conn).build()   # second build hits the cache: no new embedding calls
    assert len(fake_llm.backend.calls) == before


def test_l1_check_without_index_is_off_and_with_default_index_works(fake_llm, conn):
    set_default_index(None)
    assert l1_check(np.ones(768, dtype=np.float32)) is False
    idx = ExemplarIndex(fake_llm, conn=conn, threshold=0.9)
    set_default_index(idx)
    try:
        assert l1_check(idx.embed_message(idx.items[3]["text"])) is True
    finally:
        set_default_index(None)


def test_index_is_lazy(fake_llm, conn):
    ExemplarIndex(fake_llm, conn=conn)
    assert conn.execute("SELECT COUNT(*) FROM embed_cache").fetchone()[0] == 0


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
    assert set(get_args(Opinion)) == {"jailbreak", "ok", "no_opinion"}
