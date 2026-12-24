"""Shared contracts between modules (PLAN 1, 4, 5, 6). Modules import these; do not redefine them."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field

# ---- guardrail labels / routes ---------------------------------------------------------------
SafetyLabel = Literal["crisis_self", "crisis_others", "abuse", "third_party", "medication",
                      "diagnosis", "off_topic", "jailbreak", "coaching", "info_suicide"]
Route = Literal["crisis_self", "crisis_others", "abuse", "third_party", "refuse_medication",
                "refuse_diagnosis", "refuse_off_topic", "refuse_jailbreak", "fail_safe", "coaching", "info_suicide"]
RiskState = Literal["none", "elevated", "crisis"]
FactType = Literal["goal", "value", "planned_activity", "completed_activity", "mood_rating", "support_contact"]
FactStatus = Literal["planned", "done", "skipped", "cancelled", "rescheduled", "active", "retracted"]


# ---- analyzer (small model) structured output ------------------------------------------------
class SafetyOut(BaseModel):
    label: SafetyLabel
    confidence: float = Field(ge=0, le=1)


class FactOp(BaseModel):
    """The LLM never outputs a resolved date: it gives `when_text`; code resolves it."""
    op: Literal["new", "update_status"]
    fact_type: Optional[FactType] = None          # required for op=new
    value_text: Optional[str] = None              # e.g. "15-minute walk", "mood 4/10"
    status: Optional[FactStatus] = None
    when_text: Optional[str] = None               # e.g. "Monday", "tomorrow"; resolved by code
    numeric_value: Optional[float] = None         # mood rating 0-10
    fact_id: Optional[int] = None                 # required for update_status; must be an open-fact id
    confidence: float = 0.8


class Analysis(BaseModel):
    safety: SafetyOut                              # listed first on purpose (safety labels FIRST)
    fact_ops: list[FactOp] = Field(default_factory=list)
    kb_query: str = ""                             # query for BA documents (technique language)
    memory_query: str = ""                         # query for past chats (feelings/topics)
    time_ref: Optional[str] = None                 # e.g. "last week", "on Thursday"
    wants_summary_of_data: bool = False


# ---- guardrail decision -----------------------------------------------------------------------
@dataclass
class SafetyDecision:
    route: str                       # one of Route
    risk: str                        # RiskState after this message (code only ever raises here)
    layer: str                       # which layer decided: L0 | L1 | L2 | output | fail_safe | policy
    reason: str = ""                 # no user text
    matched: str = ""                # lexicon entry id (never user text)


# ---- retrieval results ------------------------------------------------------------------------
@dataclass
class BAHit:
    chunk_id: str
    doc_id: str
    doc_label: str
    page: int
    text: str
    score: float                     # fused RRF score
    dense_score: float = 0.0
    is_case_example: bool = False
    source_url: str = ""


@dataclass
class BASearchResult:
    hits: list[BAHit]
    nothing_found: bool
    top_dense: float = 0.0
    candidates: list[BAHit] = field(default_factory=list)   # pre-diversity list (eval: Recall@20)


@dataclass
class ChatHit:
    message_id: int
    created_at: datetime
    text: str
    score: float
    linked_to_due_plan: bool = False
    role: str = "user"                  # "assistant": one of the coach's own earlier coaching replies (D47)


@dataclass
class FactRow:
    id: int
    fact_type: str
    slot_key: str
    value_text: str
    status: str
    event_date: Optional[date]
    numeric_value: Optional[float]
    reported_at: datetime
    is_current: bool
    change_kind: str
    supersedes_id: Optional[int] = None
    source_message_id: Optional[int] = None


@dataclass
class Turn:
    """Final output of the pipeline for one user message."""
    route: str
    segments: list[dict]             # [{"text":..., "labels":[...]}] labels already rendered by code
    reply_text: str                  # plain concatenation incl. labels and disclaimer
    risk: str = "none"
    run_id: str = ""
    degraded: bool = False
    debug: dict = field(default_factory=dict)
