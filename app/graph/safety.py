"""Understanding and safety: analyzer, message embedding and NeMo input rail in parallel, then ONE policy decision."""
from __future__ import annotations

from langgraph.runtime import Runtime

from .. import logs
from ..generation.analyzer import analyze as run_analyzer
from ..guardrails import decide
from ..llm import LLMError
from .state import TurnContext, TurnState

EMBED_TASK = "SEMANTIC_SIMILARITY"   # same task as the seed vectors and the L1 exemplars


def analyze(state: TurnState, runtime: Runtime[TurnContext]) -> dict:
    """One LLM call: safety label first, then facts and search queries. A failure gives None (the policy fails safe)."""
    c = runtime.context
    errors: list[str] = []
    with c.own_conn() as conn:
        analysis, version = run_analyzer(
            c.pipe.llm, state["text"], state["today"], state["risk_before"], state["open_facts"],
            state["recent_user"], conn=conn, run_id=c.run_id, user_id=c.user_id, smart=c.smart,
            last_coach_reply=state["last_coach"], before_safe=state["before_safe"], errors=errors)
    return {"analysis": analysis, "analyzer_version": version, "analyzer_error": errors[0] if errors else ""}


def embed_message(state: TurnState, runtime: Runtime[TurnContext]) -> dict:
    """One vector for the L1 check, the jailbreak check and chat memory. None on an outage: those layers sit out."""
    c = runtime.context
    try:
        return {"vec": c.pipe.llm.embed([state["text"]], task=EMBED_TASK, conn=c.conn)[0]}
    except LLMError:
        return {"vec": None}


def nemo_input(state: TurnState, runtime: Runtime[TurnContext]) -> dict:
    """Optional NeMo input rail (only when the profile asks for it). Can add a jailbreak refusal, nothing else."""
    c = runtime.context
    return {"nemo_opinion": c.pipe._nemo_for(c.profile).second_opinion(state["text"]).opinion}


def decide_route(state: TurnState, runtime: Runtime[TurnContext]) -> dict:
    """Every layer's opinion goes into the policy; the policy alone picks the route."""
    c, l0 = runtime.context, state["l0"]
    if l0.tier == "A":
        d = decide(state["norm"], l0, None, state["risk_before"])
        logs.event("route", run_id=c.run_id, step="L0", guard_layer=d.layer, guard_decision=d.route)
        return {"decision": d}
    analysis, vec, nemo = state["analysis"], state["vec"], state.get("nemo_opinion")
    l1 = c.pipe._l1(c.conn, vec)
    sem_jb = c.pipe._sem_jailbreak(c.conn, vec) if c.smart else None
    d = decide(state["norm"], l0, analysis, state["risk_before"], l1=l1, analyzer_failed=analysis is None,
               nemo=nemo if nemo == "jailbreak" else None, sem_jb=sem_jb, smart=c.smart)
    logs.event("route", run_id=c.run_id, step="policy", guard_layer=d.layer, guard_decision=d.route,
               l1_band=l1.band, analyzer_failed=analysis is None, nemo=nemo, sem_jb=sem_jb,
               profile=c.profile.key if c.profile else "legacy")
    return {"decision": d}
