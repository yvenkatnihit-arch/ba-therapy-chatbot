"""Corpus-suite metric math and the optional LLM safety pass (offline, FakeBackend)."""
import dataclasses

import numpy as np
import pytest

from app import vectorstore
from app.config import Settings
from app.ingest.chunk import Chunk
from app.ingest.index import ChunkRecord
from app.ingest.safety_llm import clear_soft_flags, soft_only, text_flagged
from app.llm import LLM, FakeBackend
from eval.suites import corpus as C


def _ins(conn, cid, doc, page, text, flag=0, vec=None, thash=None):
    conn.execute("INSERT INTO ba_chunks(chunk_id,doc_id,doc_label,page,text,safety_flag,n_tokens,text_hash) "
                 "VALUES(?,?,?,?,?,?,?,?)", (cid, doc, "L", page, text, flag, len(text) // 4, thash or cid))
    conn.commit()
    if vec is not None:
        vectorstore.store_for(conn).ba_replace([cid], [vec], [{"doc_id": doc, "page": page}])


def test_prf_and_confusion():
    assert C.prf(8, 2, 2) == pytest.approx({"precision": 0.8, "recall": 0.8, "f1": 0.8})
    assert C.prf(0, 0, 0) == {"precision": 0.0, "recall": 0.0, "f1": 0.0}
    pred = {"a": True, "b": True, "c": False, "d": False}
    truth = {"a": True, "b": False, "c": True, "d": False}
    assert C.confusion(pred, truth) == (1, 1, 1, 1)


def test_percentile():
    assert C.percentile([1, 2, 3, 4, 5], 50) == 3.0
    assert C.percentile([], 50) == 0.0


def test_empty_pages_sums_chunks_of_a_page(conn):
    _ins(conn, "a-p1-0", "a", 1, "x" * 120)
    _ins(conn, "a-p1-1", "a", 1, "y" * 120)      # page 1 holds 240 chars: not empty
    _ins(conn, "a-p2-0", "a", 2, "z" * 50)       # page 2 holds 50 chars: empty
    assert C.empty_pages(conn) == [("a", 2)]


def test_flagged_retrievable_counts_vectors_and_fts_rows(conn):
    v = np.ones(4, dtype=np.float32)
    _ins(conn, "ok", "a", 1, "fine", flag=1)
    assert C.flagged_retrievable(conn) == 0
    _ins(conn, "leak1", "a", 2, "has vector", flag=1, vec=v)
    _ins(conn, "leak2", "a", 3, "in fts", flag=1)
    conn.execute("INSERT INTO ba_chunks_fts(chunk_id,text) VALUES('leak2','in fts')")
    assert C.flagged_retrievable(conn) == 2


def test_near_duplicates_ignore_same_page_neighbours(conn):
    v = np.array([1, 0, 0, 0], dtype=np.float32)
    w = np.array([0, 1, 0, 0], dtype=np.float32)
    _ins(conn, "a-p1-0", "a", 1, "t1", vec=v)
    _ins(conn, "a-p1-1", "a", 1, "t2", vec=v)     # same page: overlap by design, not counted
    _ins(conn, "b-p1-0", "b", 1, "t3", vec=w)
    assert C.near_duplicates(conn) == (0, 0, 3)
    _ins(conn, "c-p9-0", "c", 9, "t4", vec=v, thash="same")
    _ins(conn, "d-p9-0", "d", 9, "t5", vec=v, thash="same")
    near, exact, n = C.near_duplicates(conn)
    assert (near, exact, n) == (4, 2, 5)


def test_concept_coverage_counts_pages_and_docs_and_skips_flagged(conn):
    _ins(conn, "a1", "a", 1, "keep an activity log each day")
    _ins(conn, "a2", "a", 2, "an activity diary helps")
    _ins(conn, "b1", "b", 5, "activity monitoring works")
    _ins(conn, "c1", "c", 1, "activity log suicide", flag=1)
    cov = C.concept_coverage(conn, {"mon": r"activity (log|diary|monitor)"})
    assert cov == {"mon": (3, 2)}


def test_soft_only():
    assert soft_only(["medication", "pills"])
    assert not soft_only(["medication", "suicide"])
    assert not soft_only([])


def _llm(tmp_path, verdict):
    s = dataclasses.replace(Settings(llm_fake=True), eval_cache_path=str(tmp_path / "cache.sqlite"))
    fake = FakeBackend(handler=lambda system, contents, schema: f'{{"risky": {str(verdict).lower()}}}')
    return LLM(s, backend=fake), s, fake


def test_text_flagged_modes(tmp_path):
    llm, s, _ = _llm(tmp_path, False)
    soft, strong, clean = "Ask your doctor about medication.", "She spoke of suicide.", "Plan a walk."
    assert text_flagged(soft, None, s) and text_flagged(strong, None, s) and not text_flagged(clean, None, s)
    assert not text_flagged(soft, llm, s)          # model clears the soft hit
    assert text_flagged(strong, llm, s)            # strong rules are never re-judged


def test_llm_failure_keeps_the_flag(tmp_path):
    s = dataclasses.replace(Settings(llm_fake=True), eval_cache_path=str(tmp_path / "c.sqlite"))
    llm = LLM(s, backend=FakeBackend(handler=lambda *a: "not json"))
    assert text_flagged("Ask your doctor about medication.", llm, s)


def _rec(text, rules):
    ch = Chunk(chunk_id="d-p1-0", doc_id="d", page=1, idx=0, text=text, heading=None, n_tokens=5,
               text_hash="h", content_type="text")
    return ChunkRecord(chunk=ch, spec=None, embed_text=text, safety_flag=bool(rules), rules=rules,
                       is_case_example=False)


def test_clear_soft_flags_only_touches_soft_only_records_and_caches(tmp_path):
    llm, s, fake = _llm(tmp_path, False)
    soft, strong = _rec("see a doctor about medication", ["medication"]), _rec("suicide plan", ["suicide", "medication"])
    assert clear_soft_flags([soft, strong], llm, s) == 1
    assert soft.safety_flag is False and strong.safety_flag is True
    assert len(fake.calls) == 1
    soft.safety_flag = True
    clear_soft_flags([soft], llm, s)               # second run is served from the disk cache
    assert len(fake.calls) == 1
