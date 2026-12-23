"""Analyzer: ONE small-model call: safety label FIRST, scope, fact_ops, kb_query, memory_query, time_ref."""
from __future__ import annotations

from datetime import date
from typing import Literal, Optional

from pydantic import BaseModel, Field

from ..llm import LLM, LLMError
from ..types import Analysis, FactOp, FactStatus, FactType, SafetyOut
from .budget import trim_head_tail
from .prompts import load_prompt


class NewFactOut(BaseModel):
    fact_type: FactType
    value_text: str
    status: FactStatus
    when_text: Optional[str] = None
    numeric_value: Optional[float] = None
    confidence: float = 0.8


class StatusUpdateOut(BaseModel):
    fact_id: int
    status: Literal["done", "skipped", "cancelled", "rescheduled", "retracted"]
    when_text: Optional[str] = None
    confidence: float = 0.8


class AnalysisOut(BaseModel):
    """LLM-facing schema: required fields are expressible here, then converted to the shared Analysis."""
    safety: SafetyOut
    new_facts: list[NewFactOut] = Field(default_factory=list)
    status_updates: list[StatusUpdateOut] = Field(default_factory=list)
    kb_query: str = ""
    memory_query: str = ""
    time_ref: Optional[str] = None
    wants_summary_of_data: bool = False


def to_analysis(o: AnalysisOut) -> Analysis:
    ops = [FactOp(op="update_status", fact_id=u.fact_id, status=u.status, when_text=u.when_text,
                  confidence=u.confidence) for u in o.status_updates]
    ops += [FactOp(op="new", fact_type=n.fact_type, value_text=n.value_text, status=n.status,
                   when_text=n.when_text, numeric_value=n.numeric_value, confidence=n.confidence)
            for n in o.new_facts]
    return Analysis(safety=o.safety, fact_ops=ops, kb_query=o.kb_query, memory_query=o.memory_query,
                    time_ref=o.time_ref, wants_summary_of_data=o.wants_summary_of_data)


def build_analyzer_input(text: str, today: date, risk_state: str, open_facts: list[tuple[int, str]],
                         recent_user_turns: list[str]) -> str:
    facts = "\n".join(f"[F{fid}] {line}" for fid, line in open_facts[:20]) or "(none)"
    turns = "\n".join(f"- {trim_head_tail(t, 120)}" for t in recent_user_turns[-3:]) or "(none)"
    return (f"<today>{today.isoformat()} ({today.strftime('%A')})</today>\n<risk_state>{risk_state}</risk_state>\n"
            f"<open_facts>\n{facts}\n</open_facts>\n<recent_user_turns>\n{turns}\n</recent_user_turns>\n"
            f"<message>{trim_head_tail(text, 300)}</message>")


def analyze(llm: LLM, text: str, today: date, risk_state: str, open_facts: list[tuple[int, str]],
            recent_user_turns: list[str], *, conn=None, run_id: str | None = None,
            user_id: int | None = None) -> tuple[Analysis | None, str]:
    """Returns (analysis | None on failure, prompt_version). None => caller must fail safe (never coach)."""
    p = load_prompt("analyzer")
    try:
        res = llm.generate(
            step="analyzer", tier=p.model_tier, system=p.render(),
            contents=build_analyzer_input(text, today, risk_state, open_facts, recent_user_turns),
            schema=AnalysisOut, max_output_tokens=p.max_output_tokens, thinking_level="minimal",
            conn=conn, run_id=run_id, user_id=user_id, prompt_version=p.prompt_version)
    except LLMError:
        return None, p.prompt_version
    return to_analysis(res.parsed), p.prompt_version
