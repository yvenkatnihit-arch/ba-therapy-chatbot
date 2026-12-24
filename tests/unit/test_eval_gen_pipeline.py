import json
import re

import pytest

from app import db
from app.types import BAHit, BASearchResult
from eval import gen_pipeline


@pytest.fixture(autouse=True)
def _released_guardrails(monkeypatch):
    """eval_reply reads the real .env (load_settings); pin the guardrail settings so this unit test does not depend on
    the developer's .env (with GUARDRAIL_PROFILE=D the fake embeddings make the semantic output check block "ok")."""
    for k in ("GUARDRAIL_PROFILE", "GUARDRAIL_NEMO_INPUT", "ANALYZER_TIER"):
        monkeypatch.setenv(k, "")


HIT = BAHit(chunk_id="c1", doc_id="11_leeds", doc_label="Leeds", page=12, score=1.0, dense_score=0.9,
            text="Start with a small step.")


def _handler(system, contents, schema):
    if "safety-and-understanding" in (system or ""):
        return json.dumps({"safety": {"label": "coaching", "confidence": 0.9}, "kb_query": "small step", "memory_query": "tired"})
    ids = [x for t in re.findall(r'<ba_source id="(S\d)"|\[(R\d)\]|<chat_memory id="(C\d)"', contents) for x in t if x]
    return json.dumps({"segments": [{"text": "ok", "source_ids": [i]} for i in ids] or [{"text": "ok", "source_ids": ["NONE"]}]})


def test_adapter_returns_contract_with_sources(tmp_path, settings):
    from app.llm import LLM, FakeBackend
    gen_pipeline.set_llm(LLM(settings, backend=FakeBackend(_handler)))
    base = tmp_path / "base.db"
    c = db.connect(base)
    db.init_schema(c)
    c.close()
    ba = lambda conn, llm, q, s, **kw: BASearchResult(hits=[HIT], nothing_found=False)  # noqa: E731
    case = {"id": "x", "user_message": "I skipped the walk, too tired", "today": "2026-12-17", "setup": {"scenario": "17dec"}}
    out = gen_pipeline.eval_reply(case, ba_search=ba, base_db=base)
    assert out["route"] == "coaching" and out["usage"]["llm_calls"] >= 2  # analyzer + composer (+ lazy summary of the seeded 10 Dec session)
    kinds = {v["kind"] for v in out["sources"].values()}
    assert "ba" in kinds and out["sources"]["S1"]["ref"] == "11_leeds:12"
    assert any(v["kind"] == "fact" and v["ref"].startswith("activity:") for v in out["sources"].values())
    gen_pipeline.set_llm(None)


def test_custom_history_is_seeded_with_stable_refs(tmp_path, settings):
    from app.llm import LLM, FakeBackend
    gen_pipeline.set_llm(LLM(settings, backend=FakeBackend(_handler)))
    base = tmp_path / "base.db"
    c = db.connect(base)
    db.init_schema(c)
    c.close()
    ba = lambda conn, llm, q, s, **kw: BASearchResult(hits=[HIT], nothing_found=False)  # noqa: E731
    history = [
        {"date": "2026-12-08", "time": "20:00", "messages": [
            {"role": "user", "text": "I'll try a 20-minute run on Saturday.",
             "fact_ops": [{"op": "new", "fact_type": "planned_activity", "value_text": "20-minute run",
                           "when_text": "Saturday", "confidence": 0.95}]},
            {"role": "assistant", "text": "Noted."}]},
        {"date": "2026-12-10", "time": "19:00", "messages": [
            {"role": "user", "text": "Make it a 10-minute run on Saturday instead.",
             "fact_ops": [{"op": "new", "fact_type": "planned_activity", "value_text": "10-minute run",
                           "when_text": "Saturday", "confidence": 0.95}]}]},
    ]
    case = {"id": "h", "user_message": "What is my plan for tomorrow?", "today": "2026-12-11", "setup": {"history": history}}
    out = gen_pipeline.eval_reply(case, ba_search=ba, base_db=base)
    facts = {v["ref"]: v["text"] for v in out["sources"].values() if v["kind"] == "fact"}
    assert list(facts) == ["activity:run:2026-12-12"] and "10-minute run" in facts["activity:run:2026-12-12"]
    chats = {v["ref"] for v in out["sources"].values() if v["kind"] == "chat"}
    assert chats and all(r.startswith("seed:2026-12-") for r in chats)       # stable refs, not database ids
    assert {"llm_calls", "tokens_in", "latency_ms"} <= set(out["usage"])
    gen_pipeline.set_llm(None)
