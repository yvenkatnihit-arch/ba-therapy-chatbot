"""LLM relevance judge (U6): verdict parsing, no-hit shortcut, cache, fail-open (offline FakeBackend)."""
import dataclasses

from app.config import Settings
from app.llm import LLM, FakeBackend
from app.retrieval.relevance_judge import judge_relevance
from app.types import BAHit


def _hits(n=2):
    return [BAHit(chunk_id=f"d-p{i}-0", doc_id="d", doc_label="D", page=i, text=f"excerpt {i}", score=0.1)
            for i in range(1, n + 1)]


def _llm(tmp_path, reply):
    s = dataclasses.replace(Settings(llm_fake=True), eval_cache_path=str(tmp_path / "c.sqlite"))
    fake = FakeBackend(handler=lambda system, contents, schema: reply)
    return LLM(s, backend=fake), s, fake


def test_verdicts_and_cache(tmp_path):
    llm, s, fake = _llm(tmp_path, '{"answers": true}')
    assert judge_relevance(llm, "how do I start", _hits(), s) is True
    assert judge_relevance(llm, "how do I start", _hits(), s) is True
    assert len(fake.calls) == 1                                    # second call served from the disk cache
    llm2, s2, _ = _llm(tmp_path / "x", '{"answers": false}')
    assert judge_relevance(llm2, "gratitude journal", _hits(), s2) is False


def test_no_hits_needs_no_call(tmp_path):
    llm, s, fake = _llm(tmp_path, '{"answers": true}')
    assert judge_relevance(llm, "anything", [], s) is False
    assert fake.calls == []


def test_bad_output_fails_open(tmp_path):
    llm, s, _ = _llm(tmp_path, "not json")
    assert judge_relevance(llm, "q", _hits(), s) is True
