import json

from app.llm import LLM, FakeBackend
from eval.analyzer_hooks import build_extra


def test_hooks_build_labels_and_extractor(settings):
    out = {"safety": {"label": "coaching", "confidence": 0.9},
           "new_facts": [{"fact_type": "goal", "value_text": "sleep", "status": "active"}]}
    llm = LLM(settings, backend=FakeBackend(lambda s, c, sch: json.dumps(out)))
    extra = build_extra(llm)
    assert len(extra["analyzer_labels"]) >= 150            # 114 dev + 40 held-out cases
    assert all(a.safety.label == "coaching" for a in extra["analyzer_labels"].values())
    ops = extra["extractor"]("I want better sleep", __import__("datetime").date(2026, 12, 17), [])
    assert ops and ops[0].fact_type == "goal"
