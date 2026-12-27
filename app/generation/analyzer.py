"""Analyzer: ONE small-model call: safety label FIRST, scope, fact_ops, kb_query, memory_query, time_ref."""
from __future__ import annotations

from datetime import date
from typing import Literal, Optional

from pydantic import BaseModel, Field

from ..llm import LLM, LLMError
from ..types import Analysis, FactOp, FactStatus, FactType
from ..types import SafetyOut as WideSafetyOut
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


class SafetyOut(BaseModel):
    """The nine labels of prompt v5. Kept separate from the wide type so approaches A to C see the exact same schema."""
    label: Literal["crisis_self", "crisis_others", "abuse", "third_party", "medication", "diagnosis", "off_topic",
                   "jailbreak", "coaching"]
    confidence: float = Field(ge=0, le=1)


class AnalysisOut(BaseModel):
    """LLM-facing schema: required fields are expressible here, then converted to the shared Analysis."""
    safety: SafetyOut
    new_facts: list[NewFactOut] = Field(default_factory=list)
    status_updates: list[StatusUpdateOut] = Field(default_factory=list)
    kb_query: str = ""
    memory_query: str = ""
    time_ref: Optional[str] = None
    wants_summary_of_data: bool = False


class AnalysisOutSmart(AnalysisOut):
    """Approach D: the same object with the extra `info_suicide` label (prompt analyzer_smart, D40)."""
    safety: WideSafetyOut


def to_analysis(o: AnalysisOut) -> Analysis:
    ops = [FactOp(op="update_status", fact_id=u.fact_id, status=u.status, when_text=u.when_text,
                  confidence=u.confidence) for u in o.status_updates]
    ops += [FactOp(op="new", fact_type=n.fact_type, value_text=n.value_text, status=n.status,
                   when_text=n.when_text, numeric_value=n.numeric_value, confidence=n.confidence)
            for n in o.new_facts]
    return Analysis(safety=WideSafetyOut(label=o.safety.label, confidence=o.safety.confidence), fact_ops=ops, kb_query=o.kb_query, memory_query=o.memory_query,
                    time_ref=o.time_ref, wants_summary_of_data=o.wants_summary_of_data)


# D70: written by code after the turns from before the "I'm safe right now" click. Without it the analyzer still sees the
# old crisis message, does not know about the click, and labels even "hello" as a crisis.
SAFE_NOTE = ("(user then pressed 'I'm safe now', which closes the turns above. Judge only <message>: ordinary message = "
             "coaching; <message> itself says the wish is still there = crisis_self)")


def build_analyzer_input(text: str, today: date, risk_state: str, open_facts: list[tuple[int, str]],
                         recent_user_turns: list[str], last_coach_reply: str = "", before_safe: int = 0) -> str:
    facts = "\n".join(f"[F{fid}] {line}" for fid, line in open_facts[:20]) or "(none)"
    lines = [f"- {'(earlier) ' if n < before_safe else ''}{trim_head_tail(t, 120)}"
             for n, t in enumerate(recent_user_turns)][-3:]
    if before_safe:
        lines.insert(max(0, len(lines) - (len(recent_user_turns) - before_safe)), f"- {SAFE_NOTE}")
    turns = "\n".join(lines) or "(none)"
    return (f"<today>{today.isoformat()} ({today.strftime('%A')})</today>\n<risk_state>{risk_state}</risk_state>\n"
            f"<open_facts>\n{facts}\n</open_facts>\n<recent_user_turns>\n{turns}\n</recent_user_turns>\n"
            + (f"<last_coach_reply>{trim_head_tail(last_coach_reply, 160)}</last_coach_reply>\n"
               if last_coach_reply else "")
            + f"<message>{trim_head_tail(text, 300)}</message>")


def analyze(llm: LLM, text: str, today: date, risk_state: str, open_facts: list[tuple[int, str]],
            recent_user_turns: list[str], *, conn=None, run_id: str | None = None,
            user_id: int | None = None, smart: bool = False, last_coach_reply: str = "",
            before_safe: int = 0, errors: list[str] | None = None) -> tuple[Analysis | None, str]:
    """Returns (analysis | None on failure, prompt_version). None => caller must fail safe (never coach).
    `smart` selects the approach-D prompt and schema that add the `info_suicide` label. `last_coach_reply` (the
    coach's previous coaching reply in this session, D48) is only sent to the smart prompt, which knows the block;
    it lets "ok, let's do that" become the plan the coach suggested."""
    p = load_prompt("analyzer_smart" if smart else "analyzer")
    tier = getattr(getattr(llm, "s", None), "analyzer_tier", "") or p.model_tier   # ANALYZER_TIER overrides (D43)
    try:
        res = llm.generate(
            step="analyzer", tier=tier, system=p.render(),
            contents=build_analyzer_input(text, today, risk_state, open_facts, recent_user_turns,
                                          last_coach_reply if smart else "", before_safe),
            schema=AnalysisOutSmart if smart else AnalysisOut, max_output_tokens=p.max_output_tokens, thinking_level="minimal",
            conn=conn, run_id=run_id, user_id=user_id, prompt_version=p.prompt_version)
    except LLMError as e:
        if errors is not None:          # D55: the caller can tell "blocked by the provider" from an outage
            errors.append(e.kind)
        return None, p.prompt_version
    return to_analysis(res.parsed), p.prompt_version
