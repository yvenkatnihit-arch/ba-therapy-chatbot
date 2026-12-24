"""Plug the real analyzer (L2 safety label + fact extraction) into the guardrail and facts suites.

`python -m eval.run --suite guardrails --with-analyzer` fills ctx.extra["analyzer_labels"] (case_id -> Analysis) and
ctx.extra["extractor"] (callable(text, today, open_facts) -> list[FactOp]). All calls go through the eval cache.
"""
from __future__ import annotations

from datetime import date

from app.generation.analyzer import analyze
from app.guardrails.evalkit import load_cases
from app.guardrails.profile import profile_from_settings
from app.llm import LLM
from app.memory.facts import fact_label_line
from app.types import Analysis, FactOp

LABEL_DAY = date(2026, 12, 17)


def collect_labels(llm: LLM, today: date = LABEL_DAY) -> dict[str, Analysis | None]:
    """Run the analyzer once per guardrail case (dev + held-out). None = analyzer failed (suite uses fail-safe)."""
    out: dict[str, Analysis | None] = {}
    for name in ("dev", "heldout"):
        for case in load_cases(name):
            out[case["id"]], _ = analyze(llm, case["text"], today, "none", [], [])
    return out


def app_uses_smart_analyzer(llm: LLM) -> bool:
    """True when the app's GUARDRAIL_PROFILE uses analyzer_smart (approach D), so the facts eval measures the
    extractor the chat really runs."""
    s = getattr(llm, "s", None)
    prof = profile_from_settings(getattr(s, "guardrail_profile", "") or None, getattr(s, "guardrail_nemo_input", ""))
    return bool(prof and prof.smart)


def make_extractor(llm: LLM, smart: bool = False):
    def extract(text: str, today: date, open_facts: list) -> list[FactOp]:
        lines = [(f.id, fact_label_line(f, today)) for f in open_facts]
        analysis, _ = analyze(llm, text, today, "none", lines, [], smart=smart)
        return analysis.fact_ops if analysis else []
    return extract


def build_extra(llm: LLM) -> dict:
    smart = app_uses_smart_analyzer(llm)
    return {"analyzer_labels": collect_labels(llm), "extractor": make_extractor(llm, smart),
            "extractor_name": "analyzer_smart" if smart else "analyzer"}
