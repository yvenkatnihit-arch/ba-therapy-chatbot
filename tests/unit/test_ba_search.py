"""Retrieval behaviour on a small synthetic corpus (FakeBackend hashed bag-of-words embeddings)."""
import dataclasses

import numpy as np
import pytest

from app import vectorstore
from app.config import Settings
from app.retrieval import ba_search
from app.retrieval.ba_search import VARIANTS, build_fts_query, diversify, fts_terms, search

CORPUS = [
    # doc, page, text, flagged, case
    ("guideA", 1, "activity monitoring means writing down what you do each hour and how your mood feels", 0, 0),
    ("guideA", 2, "activity scheduling plans pleasant activities into your week so mood can improve", 0, 0),
    ("guideA", 3, "avoidance keeps low mood going because avoiding things removes chances to feel better", 0, 0),
    ("guideA", 4, "graded tasks break a big job into small steps that feel manageable", 0, 0),
    ("guideB", 1, "values describe what matters to you such as family health and learning", 0, 0),
    ("guideB", 2, "tiredness and low energy make starting hard so begin with a five minute walk", 0, 0),
    ("guideC", 7, "a story about Jane who stopped seeing friends and then started a short walk", 0, 1),
    ("guideC", 8, "suicide risk assessment questions for clinicians about activity and mood", 1, 0),
    ("guideD", 1, "relapse prevention plan lists early warning signs and helpful activities", 0, 0),
]


def _settings(**kw):
    return dataclasses.replace(Settings(llm_fake=True), **kw)


@pytest.fixture()
def corpus(conn, fake_llm):
    ba_search.clear_cache()
    vecs = fake_llm.embed([t for _, _, t, _, _ in CORPUS], task="RETRIEVAL_DOCUMENT", conn=conn)
    ids, vs, metas = [], [], []
    for i, (doc, page, text, flag, case) in enumerate(CORPUS):
        cid = f"{doc}-p{page}-0"
        conn.execute(
            "INSERT INTO ba_chunks(chunk_id,doc_id,doc_label,page,text,safety_flag,is_case_example,"
            "source_url) VALUES(?,?,?,?,?,?,?,?)",
            (cid, doc, f"Label {doc}", page, text, flag, case, "https://x.test"))
        if not flag:
            conn.execute("INSERT INTO ba_chunks_fts(chunk_id,text) VALUES(?,?)", (cid, text))
            ids.append(cid), vs.append(vecs[i]), metas.append({"doc_id": doc, "page": page})
    conn.commit()
    vectorstore.store_for(conn).ba_replace(ids, vs, metas)
    return conn


# ---- FTS query sanitising ------------------------------------------------------------------------
HOSTILE = ['"', "OR", "AND NOT", "*", "NEAR(", 'NEAR("a" "b", 3)', "a OR", "\"unbalanced quote", "col:value",
           "text: x", "^start", "-minus", "(((", ")", "{} []", "'; DROP TABLE ba_chunks; --", "\x00", "𝕌𝕟𝕚𝕔𝕠𝕕𝕖",
           "AND", "NOT", "a*b", "ba_chunks_fts MATCH", "chunk_id:c1 OR text:*"]


@pytest.mark.parametrize("hostile", HOSTILE)
@pytest.mark.parametrize("variant", VARIANTS)
def test_hostile_input_never_raises(corpus, fake_llm, hostile, variant):
    res = search(corpus, fake_llm, hostile, _settings(), variant=variant)
    assert isinstance(res.nothing_found, bool)


def test_fts_query_is_only_quoted_terms():
    q = build_fts_query('He said "OR" NEAR( * activity -mood')
    assert q is not None
    for part in q.split(" OR "):
        assert part.startswith('"') and part.endswith('"') and part.count('"') == 2
        assert part.strip('"').replace("'", "").isalnum() or part.strip('"').isalnum()
    assert build_fts_query("the and of") is None and build_fts_query("") is None and build_fts_query('"*(') is None


def test_fts_terms_drop_stopwords_numbers_and_duplicates():
    assert fts_terms("The walk, the WALK and 12 steps!") == ["walk", "steps"]


def test_stemmed_query_uses_prefix_operator():
    q = build_fts_query("avoiding activities", stem=True)
    assert '"avoid"*' in q and '"activ"*' in q


# ---- retrieval ---------------------------------------------------------------------------------
def test_unknown_variant_and_empty_query(corpus, fake_llm):
    with pytest.raises(ValueError):
        search(corpus, fake_llm, "x", _settings(), variant="magic")
    res = search(corpus, fake_llm, "   ", _settings())
    assert res.hits == [] and res.nothing_found


def test_hybrid_finds_the_matching_chunk_and_never_returns_flagged(corpus, fake_llm):
    res = search(corpus, fake_llm, "suicide risk assessment questions for clinicians", _settings())
    assert all(h.chunk_id != "guideC-p8-0" for h in res.hits + res.candidates)
    res = search(corpus, fake_llm, "activity scheduling plans pleasant activities", _settings())
    assert res.hits[0].chunk_id == "guideA-p2-0"
    assert res.hits[0].doc_label == "Label guideA" and res.hits[0].page == 2


@pytest.mark.parametrize("variant", VARIANTS)
def test_each_variant_returns_valid_hits(corpus, fake_llm, variant):
    res = search(corpus, fake_llm, "tiredness low energy walk", _settings(), variant=variant)
    assert 1 <= len(res.hits) <= 4
    assert res.hits[0].doc_id == "guideB"
    assert all(-1.0 <= h.dense_score <= 1.0 for h in res.hits)


def test_case_example_flag_is_kept(corpus, fake_llm):
    res = search(corpus, fake_llm, "Jane stopped seeing friends short walk", _settings())
    jane = [h for h in res.hits if h.chunk_id == "guideC-p7-0"]
    assert jane and jane[0].is_case_example is True


def test_per_doc_cap_and_keep(corpus, fake_llm):
    s = _settings(ba_max_per_doc=2, ba_keep=4)
    res = search(corpus, fake_llm, "activity mood activities plans steps", s)
    per_doc: dict[str, int] = {}
    for h in res.hits:
        per_doc[h.doc_id] = per_doc.get(h.doc_id, 0) + 1
    assert max(per_doc.values()) <= 2 and len(res.hits) == 4
    res1 = search(corpus, fake_llm, "activity mood activities plans steps", _settings(ba_max_per_doc=1))
    assert len({h.doc_id for h in res1.hits}) == len(res1.hits)


def test_diversify_unit():
    class Idx:
        meta = [{"doc_id": d, "page": i} for i, d in enumerate("AAAAABBC")]

    order = list(range(8))
    assert diversify(order, Idx, top_k=8, keep=4, max_per_doc=2) == [0, 1, 5, 6]
    # pool too narrow for the cap: backfill from later candidates
    assert diversify(order, Idx, top_k=3, keep=4, max_per_doc=2) == [0, 1, 5, 6]
    assert diversify(order, Idx, top_k=8, keep=2, max_per_doc=2) == [0, 1]


def test_diversify_takes_one_chunk_per_page():
    class Idx:                                    # chunks 0 and 1 are two pieces of page A:3 (D56)
        meta = [{"doc_id": "A", "page": 3}, {"doc_id": "A", "page": 3}, {"doc_id": "A", "page": 4},
                {"doc_id": "B", "page": 1}, {"doc_id": "C", "page": 9}]

    assert diversify(list(range(5)), Idx, top_k=8, keep=4, max_per_doc=2) == [0, 2, 3, 4]


def test_candidates_are_the_pre_diversity_top_list(corpus, fake_llm):
    res = search(corpus, fake_llm, "activity mood activities plans steps", _settings(ba_max_per_doc=1))
    assert len(res.candidates) >= len(res.hits)
    assert len(res.candidates) <= 20
    assert {h.chunk_id for h in res.hits} <= {h.chunk_id for h in res.candidates}


def test_nothing_found_uses_best_dense_score_of_final_hits(corpus, fake_llm):
    q = "activity scheduling plans pleasant activities"
    base = search(corpus, fake_llm, q, _settings(ba_min_score=0.0))
    assert not base.nothing_found and base.top_dense == max(h.dense_score for h in base.hits)
    assert search(corpus, fake_llm, q, _settings(ba_min_score=base.top_dense - 1e-6)).nothing_found is False
    assert search(corpus, fake_llm, q, _settings(ba_min_score=base.top_dense + 1e-3)).nothing_found is True


def test_no_dense_match_means_nothing_found(corpus, fake_llm):
    res = search(corpus, fake_llm, "zzzz qqqq xxxx", _settings(ba_min_score=0.2))
    assert res.nothing_found


def test_empty_corpus_is_nothing_found(conn, fake_llm):
    ba_search.clear_cache()
    res = search(conn, fake_llm, "activity", _settings())
    assert res.hits == [] and res.nothing_found


def test_cache_rebuilds_when_the_chunk_table_changes(corpus, fake_llm):
    s = _settings()
    search(corpus, fake_llm, "relapse prevention plan", s)
    vec = fake_llm.embed(["brand new chunk about gardening"], task="RETRIEVAL_DOCUMENT", conn=corpus)[0]
    corpus.execute("INSERT INTO ba_chunks(chunk_id,doc_id,doc_label,page,text) VALUES(?,?,?,?,?)",
                   ("new-p1-0", "new", "Label new", 1, "brand new chunk about gardening"))
    vectorstore.store_for(corpus).ba_replace(["new-p1-0"], [np.asarray(vec)], [{"doc_id": "new", "page": 1}])
    corpus.execute("INSERT INTO ba_chunks_fts(chunk_id,text) VALUES('new-p1-0','brand new chunk about gardening')")
    corpus.commit()
    assert search(corpus, fake_llm, "gardening", s).hits[0].chunk_id == "new-p1-0"
