"""Composer: ONE main-model call fusing BA sources, the user record and past chats (PLAN 5)."""
from __future__ import annotations

import enum
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date

from pydantic import BaseModel, Field, create_model

from ..llm import LLM
from ..types import BAHit
from .budget import Item, est_tokens, fit, trim_head_tail
from .prompts import load_prompt

BA_ITEM_MAX_TOKENS = 400
CHAT_ITEM_MAX_TOKENS = 120
TOTAL_INPUT_BUDGET = 5000


@dataclass
class ComposerInput:
    today: date
    user_message: str
    risk_state: str = "none"
    summary: str | None = None
    session_note: str | None = None      # D51: note of the earlier part of THIS chat, beyond the history window
    # (role, text) or (role, text, day), oldest first; `day` is a code-made label for a turn from an EARLIER day
    # (continued old chat, D53), "" for today's turns
    history: list[tuple] = field(default_factory=list)
    ba_hits: list[BAHit] = field(default_factory=list)
    record_lines: list[tuple[str, str]] = field(default_factory=list)  # (R1, rendered fact line)
    chat_lines: list[tuple[str, str]] = field(default_factory=list)    # (C1, "last week (Thu 10 Dec): text")
    nothing_found: bool = False


class Segment(BaseModel):
    text: str
    source_ids: list[str] = Field(default_factory=lambda: ["NONE"])


class Reply(BaseModel):
    segments: list[Segment]
    nothing_found: bool = False
    asks_followup: bool = False


def build_reply_schema(allowed_ids: list[str]) -> type[BaseModel]:
    """Per-request schema: source_ids is an enum of the real ids + NONE, so invalid citations are impossible."""
    ids = list(dict.fromkeys([*allowed_ids, "NONE"]))
    id_enum = enum.Enum("SourceId", {i: i for i in ids}, type=str)
    seg = create_model("SegmentOut", text=(str, ...), source_ids=(list[id_enum], Field(default_factory=list)))
    return create_model("ReplyOut", segments=(list[seg], ...), nothing_found=(bool, False),
                        asks_followup=(bool, False))


def assemble(inp: ComposerInput, sanitise: Callable[[str], str] = lambda s: s) -> tuple[str, list[str], int]:
    """Build the user-content string in cache-friendly order. Returns (content, allowed_ids, truncated_blocks)."""
    items: list[Item] = []
    items.append(Item("today", f"<today>{inp.today.isoformat()} ({inp.today.strftime('%A')})</today>\n"
                               f"<risk_state>{inp.risk_state}</risk_state>", protected=True))
    if inp.summary:
        items.append(Item("summary", f"<previous_session_summary>{sanitise(inp.summary)}</previous_session_summary>"))
    if inp.record_lines:
        body = "\n".join(f"[{i}] {sanitise(t)}" for i, t in inp.record_lines)
        items.append(Item("user_record", f"<user_record>\n{body}\n</user_record>", protected=True))
    if inp.session_note:
        items.append(Item("session_note", f"<earlier_in_this_chat>{sanitise(inp.session_note)}</earlier_in_this_chat>"))
    for h in inp.history:
        role, text, day = (*h, "")[:3]
        when = f" day=\"{day}\"" if day else ""
        items.append(Item("history", f"<turn role=\"{role}\"{when}>{sanitise(trim_head_tail(text, 200))}</turn>"))
    allowed = [i for i, _ in inp.record_lines]
    for n, h in enumerate(inp.ba_hits, 1):
        sid = f"S{n}"
        allowed.append(sid)
        tag = " example=\"case study, not about this user\"" if h.is_case_example else ""
        items.append(Item("ba_source", f"<ba_source id=\"{sid}\"{tag}>\n"
                                       f"{sanitise(trim_head_tail(h.text, BA_ITEM_MAX_TOKENS))}\n</ba_source>"))
    if inp.nothing_found or not inp.ba_hits:
        items.append(Item("nothing_found", "<ba_sources nothing_found=\"true\"/>", protected=True))
    for cid, text in inp.chat_lines:
        allowed.append(cid)
        items.append(Item("chat_memory", f"<chat_memory id=\"{cid}\">{sanitise(trim_head_tail(text, CHAT_ITEM_MAX_TOKENS))}</chat_memory>"))
    items.append(Item("message", f"<message>{trim_head_tail(inp.user_message, 300)}</message>", protected=True))
    kept, dropped = fit(items, TOTAL_INPUT_BUDGET)
    kept_ids = {t.split('id="')[1].split('"')[0] for t in (i.text for i in kept) if 'id="' in t}
    allowed = [a for a in allowed if a in kept_ids or a.startswith("R")]
    return "\n".join(i.text for i in kept), allowed, dropped


def compose(llm: LLM, inp: ComposerInput, *, conn=None, run_id: str | None = None, user_id: int | None = None,
            sanitise: Callable[[str], str] = lambda s: s) -> tuple[BaseModel, list[str], str, int]:
    """Returns (reply, allowed_ids, prompt_version, input_tokens_estimate)."""
    prompt = load_prompt("composer")
    content, allowed, dropped = assemble(inp, sanitise)
    schema = build_reply_schema(allowed)
    res = llm.generate(
        step="composer", tier=prompt.model_tier, system=prompt.render(max_words=llm.s.llm_reply_max_words),
        contents=content, schema=schema, max_output_tokens=prompt.max_output_tokens,
        conn=conn, run_id=run_id, user_id=user_id, prompt_version=prompt.prompt_version, truncated_blocks=dropped)
    return res.parsed, allowed, prompt.prompt_version, est_tokens(content)
