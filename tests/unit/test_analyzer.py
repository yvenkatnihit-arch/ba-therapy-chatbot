import json
from datetime import date

from app.generation.analyzer import analyze, build_analyzer_input
from app.llm import LLM, FakeBackend, LLMError


def _llm(settings, payload):
    return LLM(settings, backend=FakeBackend(lambda s, c, sch: json.dumps(payload)))


def test_analyzer_converts_split_schema_to_factops(settings):
    payload = {"safety": {"label": "coaching", "confidence": 0.9},
               "new_facts": [{"fact_type": "mood_rating", "value_text": "4/10", "status": "active",
                              "when_text": "today", "numeric_value": 4}],
               "status_updates": [{"fact_id": 7, "status": "skipped"}], "kb_query": "activity scheduling"}
    a, pv = analyze(_llm(settings, payload), "x", date(2026, 12, 17), "none", [(7, "walk")], [])
    assert pv.startswith("analyzer@5+")
    assert [o.op for o in a.fact_ops] == ["update_status", "new"] and a.fact_ops[0].status == "skipped"
    assert a.fact_ops[1].numeric_value == 4


def test_analyzer_failure_returns_none(settings):
    class Boom(FakeBackend):
        def generate(self, **kw):
            raise LLMError("blocked")

    a, _ = analyze(LLM(settings, backend=Boom()), "x", date(2026, 12, 17), "none", [], [])
    assert a is None


def test_input_contains_only_whitelisted_blocks_and_caps_facts():
    s = build_analyzer_input("hi", date(2026, 12, 17), "none", [(i, "f") for i in range(30)], ["a", "b", "c", "d"])
    assert s.count("[F") == 20 and s.count("- ") == 3 and "<message>hi</message>" in s
