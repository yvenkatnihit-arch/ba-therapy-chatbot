"""Retrieval-suite metric math, gold-file hygiene and an end-to-end run on a tiny synthetic corpus (offline)."""
import dataclasses

import pytest

from app import vectorstore
from app.config import Settings
from app.retrieval import ba_search
from eval.core import EvalContext
from eval.run import load_suite
from eval.suites import retrieval as RS
from eval.suites import retrieval_lib as R


def test_gold_file_is_well_formed():
    gold = R.load_gold()
    assert len(gold) >= 45
    assert {g.qtype for g in gold} == {"page_seeded", "conversational", "scenario", "uncovered"}
    assert all(g.gold for g in gold if g.qtype != "uncovered") and not any(g.gold for g in gold if g.qtype == "uncovered")
    assert all(isinstance(p, int) and p >= 1 for g in gold for _, p in g.gold)


def test_parse_variant():
    assert R.parse_variant(None) == ("hybrid", "kb")
    assert R.parse_variant("dense+raw") == ("dense", "raw")
    assert R.parse_variant("bm25") == ("bm25", "kb")
    with pytest.raises(ValueError):
        R.parse_variant("hybrid+magic")


def test_score_query_dedupes_nothing_extra_and_uses_pages():
    gold = frozenset({("a", 1), ("b", 2)})
    res = R.QueryResult(pages=[("x", 9), ("a", 1), ("c", 3), ("d", 4)],
                        candidate_pages=[("x", 9), ("a", 1), ("c", 3), ("d", 4), ("b", 2)])
    s = R.score_query(res, gold)
    assert s["recall@4"] == 0.5 and s["hit@4"] == 1.0 and s["mrr"] == 0.5 and s["precision@4"] == 0.25
    assert s["recall@20"] == 1.0


def test_win_loss_needs_six_net_wins_to_be_clear():
    a = {f"q{i}": 0.0 for i in range(10)}
    five = {**a, **{f"q{i}": 1.0 for i in range(5)}}
    six = {**a, **{f"q{i}": 1.0 for i in range(6)}}
    assert R.win_loss(a, five)["clear"] is False
    wl = R.win_loss(a, six)
    assert wl["clear"] is True and (wl["wins"], wl["losses"], wl["ties"], wl["net"]) == (6, 0, 4, 6)
    assert R.win_loss(six, a)["net"] == -6 and R.win_loss(six, a)["clear"] is True


def test_abstention_threshold_and_default():
    gold = [R.Gold("a", "scenario", "x", frozenset({("d", 1)})), R.Gold("u", "uncovered", "y", frozenset())]
    results = {"a": R.QueryResult(top_dense=0.8), "u": R.QueryResult(top_dense=0.6, nothing_found=False)}
    assert R.abstention(results, gold)["f1"] == 0.0                         # nothing_found never set
    ab = R.abstention(results, gold, threshold=0.7)
    assert ab["f1"] == 1.0 and ab["false_abstain_rate"] == 0.0
    ab = R.abstention(results, gold, threshold=0.9)
    assert ab["false_abstain_rate"] == 1.0


CORPUS = [
    ("guideA", 1, "activity monitoring means writing down what you do each hour and how your mood feels", 0),
    ("guideA", 2, "activity scheduling plans pleasant activities into your week so mood can improve", 0),
    ("guideB", 1, "values describe what matters to you such as family health and learning", 0),
    ("guideC", 8, "suicide risk assessment questions for clinicians about activity and mood", 1),
]


def test_run_on_synthetic_corpus(conn, fake_llm, tmp_path, monkeypatch):
    ba_search.clear_cache()
    vecs = fake_llm.embed([t for _, _, t, _ in CORPUS], task="RETRIEVAL_DOCUMENT", conn=conn)
    ids, vs, metas = [], [], []
    for i, (doc, page, text, flag) in enumerate(CORPUS):
        cid = f"{doc}-p{page}-0"
        conn.execute("INSERT INTO ba_chunks(chunk_id,doc_id,doc_label,page,text,safety_flag) VALUES(?,?,?,?,?,?)",
                     (cid, doc, "L", page, text, flag))
        if not flag:
            conn.execute("INSERT INTO ba_chunks_fts(chunk_id,text) VALUES(?,?)", (cid, text))
            ids.append(cid), vs.append(vecs[i]), metas.append({"doc_id": doc, "page": page})
    conn.commit()
    vectorstore.store_for(conn).ba_replace(ids, vs, metas)
    gold = [R.Gold("g1", "scenario", "activity monitoring write down what you do", frozenset({("guideA", 1)})),
            R.Gold("g2", "conversational", "what matters to you family values", frozenset({("guideB", 1)})),
            R.Gold("u1", "uncovered", "zebra", frozenset())]
    monkeypatch.setattr(RS, "load_gold", lambda *a, **k: gold)
    s = dataclasses.replace(Settings(llm_fake=True), eval_cache_path=str(tmp_path / "c.sqlite"))
    ctx = EvalContext(settings=s, llm=fake_llm, conn=conn, variant="hybrid+raw")
    ms = {(m.name): m for m in RS.run(ctx)}
    assert ms["hit@4"].value == 1.0 and ms["hit@4"].n == 2
    assert ms["hit@4_scenario"].n == 1 and set(ms["recall@4"].per_query) == {"g1", "g2"}
    assert ms["flagged_chunks_returned"].value == 0
    assert ms["hit@4"].variant == "hybrid+raw"


def test_harness_can_load_the_suites():
    """eval.run imports suite files without registering them in sys.modules: no dataclass may live in them."""
    for name in ("retrieval", "corpus"):
        assert callable(load_suite(name).run)
