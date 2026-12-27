"""What flows through the turn graph.

TurnState   the data of one message, filled in by the nodes. It lives in memory for the length of one turn only: the
            graph has no checkpointer, because the messages table already is the durable record and a checkpoint would
            be a second copy of the chat that "delete my data" would have to find (D63).
TurnContext what the nodes work WITH (connection, clock, services). LangGraph passes it to every node as
            `runtime.context`; it is never part of the state.
"""
from __future__ import annotations

import operator
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import TYPE_CHECKING, Annotated, Any, TypedDict

import numpy as np

from .. import logs
from ..clock import Clock
from ..db import connect
from ..generation.composer import ComposerInput
from ..guardrails import L0Result
from ..guardrails.profile import GuardrailProfile
from ..memory.sessions import SessionInfo
from ..types import Analysis, BASearchResult, ChatHit, SafetyDecision, Turn

if TYPE_CHECKING:  # pragma: no cover
    from ..pipeline import Pipeline


@dataclass
class Draft:
    """A finished reply that is not saved yet. Every path through the graph ends by handing one to `save_reply`."""
    route: str
    segments: list[dict]
    text: str
    risk: str
    label: str                             # safety label stored with the user's message
    prompt_version: str | None = None
    degraded: bool = False
    debug: dict = field(default_factory=dict)


class TurnInput(TypedDict):
    text: str


class TurnOutput(TypedDict, total=False):
    turn: Turn
    duplicate: bool


class TurnState(TurnInput, TurnOutput, total=False):
    # intake
    now: datetime
    today: date
    country: str
    risk_before: str                       # stored risk at the start of the turn, after the time rule
    session: SessionInfo
    norm: str
    l0: L0Result
    msg_id: int | None                     # None: this client_turn_id was already saved
    # understanding (parallel nodes; each writes its own keys)
    open_facts: list[tuple[int, str]]
    recent_user: list[str]
    before_safe: int                       # how many of recent_user came before "I'm safe right now" (D70)
    last_coach: str
    analysis: Analysis | None
    analyzer_version: str | None
    analyzer_error: str                    # LLMError kind when the analyzer failed ("blocked": provider refused, D55)
    vec: np.ndarray | None
    nemo_opinion: str | None
    decision: SafetyDecision
    # coaching
    needs_clarify: bool
    due_sources: list[int]
    record_items: list[Any]
    ba: BASearchResult
    history: list[dict]
    chat_hits: list[ChatHit]
    embed_calls: Annotated[int, operator.add]
    composer_input: ComposerInput
    label_map: dict[str, str]
    sources: dict[str, dict]
    reply: Any                             # the composer's structured reply (schema is built per request)
    allowed_ids: list[str]
    cited_ids: list[str]
    composer_version: str
    failure: str                           # "retrieval:<kind>" or "composer:<kind>": a needed service is down
    violation: str                         # the output guardrail that stopped the reply
    replace_route: str
    draft: Draft


@dataclass(frozen=True)
class TurnContext:
    pipe: Pipeline
    conn: sqlite3.Connection
    user_id: int
    run_id: str
    clock: Clock
    profile: GuardrailProfile | None = None
    client_turn_id: str | None = None
    force_new_session: bool = False
    user_confirmed_safe: bool = False

    @property
    def smart(self) -> bool:
        return bool(self.profile and self.profile.smart)

    @contextmanager
    def own_conn(self) -> Iterator[sqlite3.Connection | None]:
        """A separate connection for a node that writes while another one runs. None without a database file
        (in-memory tests), where nodes run one at a time anyway."""
        conn = connect(self.pipe.db_path) if self.pipe.db_path else None
        try:
            yield conn
        finally:
            if conn:
                conn.close()

    def set_risk(self, risk: str, old: str) -> None:
        if risk != old:
            self.conn.execute("UPDATE users SET risk_state=?, risk_updated_at=? WHERE id=?",
                              (risk, self.clock.now().isoformat(timespec="seconds"), self.user_id))
            self.conn.commit()
            logs.event("risk_change", user=logs.hash_id(self.user_id), state_from=old, state_to=risk)
