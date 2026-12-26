"""Last nodes of a turn: output guardrails, the reply (rendered or a code template), and saving it.

Each reply node returns a Draft; `save_reply` is the only place that stores one. Crisis, refusal and outage replies are
code templates, never LLM text."""
from __future__ import annotations

import json

from langgraph.runtime import Runtime

from .. import logs
from ..auth import get_user
from ..generation.render import CLARIFY_LINE, NOT_FOUND_LINE, PARTIAL_LINE, asks_for_guidance, render
from ..guardrails import CRISIS_ROUTES, contacts_footer, needs_footer, render_route
from ..guardrails.output_check import mentions_medication
from ..guardrails.templates import has_contacts
from ..llm import LLMError
from ..memory import facts as facts_mod
from ..memory import sessions as sess
from ..types import Turn
from .safety import EMBED_TASK
from .state import Draft, TurnContext, TurnState

GUARDRAIL_LABEL = "[Guardrail]"
FACT_SAFE_REFUSALS = ("refuse_medication", "refuse_diagnosis", "refuse_off_topic")   # D57: benign facts still saved


def _template(text: str) -> tuple[list[dict], str]:
    return [{"text": text, "labels": [GUARDRAIL_LABEL], "source_ids": []}], f"{text} {GUARDRAIL_LABEL}"


# ------------------------------------------------------------------------------------- coaching replies
def check_output(state: TurnState, runtime: Runtime[TurnContext]) -> dict:
    """Id check, regex, semantic check per sentence, NeMo. The first layer that objects stops the reply."""
    c = runtime.context
    plain = " ".join(s.text for s in state["reply"].segments)
    chk = c.pipe._check_reply(c, plain, state["cited_ids"], set(state["allowed_ids"]))
    if chk.ok:
        return {"violation": ""}
    logs.event("output_check_failed", level="WARNING", run_id=c.run_id, violation=chk.violation)
    return {"violation": chk.violation or "unknown", "replace_route": chk.replace_route or "refuse_off_topic"}


def _coach_debug(state: TurnState) -> dict:
    return {"sources": state.get("sources", {}), "nothing_found": state["ba"].nothing_found}


def render_reply(state: TurnState, runtime: Runtime[TurnContext]) -> dict:
    """Code adds everything that is not the coach's words: labels, disclaimer, footer, not-found and clarify lines."""
    c, d, reply, ba = runtime.context, state["decision"], state["reply"], state["ba"]
    first = not c.conn.execute("SELECT 1 FROM messages WHERE session_id=? AND role='assistant' LIMIT 1",
                               (state["session"].id,)).fetchone()
    footer = contacts_footer(state["country"]) if (d.risk == "elevated" or needs_footer(d)) else ""
    segs, text = render(reply, state["label_map"], disclaimer=first, footer=footer)
    cites_ba = any(i.startswith("S") for i in state["cited_ids"])
    # a pure recall question ("what did I say?") needs no BA; D61: nor does a statement that asks nothing
    asked_ba = bool(state["analysis"].kb_query.strip()) and asks_for_guidance(state["text"])
    # D58: the composer's own "the excerpts do not answer this" flag counts too (it read them; the cosine cut-off alone
    # misses most uncovered questions). Never contradict a [BA guide] citation: with one, the code line says the
    # guidance is the closest general one instead of "couldn't find".
    composer_nf = bool(getattr(reply, "nothing_found", False))
    debug = {**_coach_debug(state), "composer_nothing_found": composer_nf,
             "not_found_line": (ba.nothing_found or composer_nf) and asked_ba and not cites_ba,
             "partial_line": composer_nf and asked_ba and cites_ba}
    line = NOT_FOUND_LINE if debug["not_found_line"] else PARTIAL_LINE if debug["partial_line"] else ""
    if line:
        segs.insert(0, {"text": line, "labels": [], "source_ids": [], "code": True})
        text = f"{line} {text}"
    if state["needs_clarify"]:
        segs.append({"text": CLARIFY_LINE, "labels": [], "source_ids": [], "code": True})
        text = f"{text}\n{CLARIFY_LINE}"
    return {"draft": Draft("coaching", segs, text, d.risk, state["analysis"].safety.label,
                           state["composer_version"], debug=debug)}


def blocked_reply(state: TurnState, runtime: Runtime[TurnContext]) -> dict:
    """An output guardrail stopped the composed reply: the matching template goes out instead."""
    segs, text = _template(render_route(state["replace_route"], state["country"]))
    v = state["violation"]
    return {"draft": Draft(state["replace_route"], segs, text, state["decision"].risk, "coaching",
                           state["composer_version"],
                           debug={**_coach_debug(state), "output_violation": v, "error_type": f"output_check:{v}"})}


def outage_reply(state: TurnState, runtime: Runtime[TurnContext]) -> dict:
    """Retrieval or the composer is down. Fail safe: contacts and "try again", or the crisis template under risk."""
    at_risk = state["risk_before"] != "none"
    route = "crisis_self" if at_risk else "fail_safe"
    segs, text = _template(render_route(route, state["country"]))
    return {"draft": Draft(route, segs, text, state["decision"].risk if at_risk else state["risk_before"], "coaching",
                           state["analyzer_version"], degraded=True,
                           debug={**_coach_debug(state), "error_type": state["failure"]})}


# ------------------------------------------------------------------------------------- policy templates
def _refusal_facts(state: TurnState, c: TurnContext) -> list[dict]:
    """D57: "I walked today, should I double my sertraline?" gets the medication refusal, but the walk is still
    saved. Only on medication, diagnosis and off-topic refusals with no raised risk (never on crisis, abuse,
    jailbreak or fail-safe turns), never a fact that mentions a drug, dose or medication, and only what the
    normal write path accepts. Returns one code-written [User record] segment naming what was saved."""
    d, analysis = state["decision"], state.get("analysis")
    if d.route not in FACT_SAFE_REFUSALS or d.risk != "none" or analysis is None or not analysis.fact_ops:
        return []
    ops = [o for o in analysis.fact_ops if not mentions_medication(o.value_text or "")]
    changes = facts_mod.apply_fact_ops(c.conn, c.user_id, ops, today=state["today"], reported_at=state["now"],
                                       source_message_id=state["msg_id"], session_id=state["session"].id)
    rows = [facts_mod.get_fact(c.conn, c.user_id, ch.fact_id) for ch in changes if ch.written]
    lines = [facts_mod.fact_label_line(f, state["today"]) for f in rows if f is not None]
    if not lines:
        return []
    return [{"text": "Noted in your record: " + "; ".join(lines) + ".", "labels": ["[User record]"],
             "source_ids": [], "code": True}]


def template_reply(state: TurnState, runtime: Runtime[TurnContext]) -> dict:
    """Crisis, refusal or fail-safe, straight from the policy. No composer call."""
    c, d, analysis = runtime.context, state["decision"], state.get("analysis")
    ran = state["l0"].tier != "A"                       # a regex crisis never reaches the analyzer
    failed = ran and analysis is None
    error = state.get("analyzer_error", "")
    name = "fail_safe_blocked" if d.route == "fail_safe" and failed and error == "blocked" else d.route   # D55
    body = render_route(name, state["country"])
    if needs_footer(d) and d.route not in CRISIS_ROUTES and not has_contacts(name):   # contacts once, never twice
        body += "\n\n" + contacts_footer(state["country"])
    segs, text = _template(body)
    noted = _refusal_facts(state, c)
    if noted:
        segs += noted
        text += f"\n\n{noted[0]['text']} [User record]"
    return {"draft": Draft(d.route, segs, text, d.risk, analysis.safety.label if analysis else f"l0_{d.layer}",
                           state.get("analyzer_version"), degraded=failed,
                           debug={"decision_layer": d.layer, "reason": d.reason, "analyzer_error": error,
                                  "error_type": f"analyzer:{error or 'failed'}" if failed else ""})}


# ------------------------------------------------------------------------------------- persistence
def save_reply(state: TurnState, runtime: Runtime[TurnContext]) -> dict:
    """Store the decision, the vectors and the reply exactly as shown. Crisis turns never enter chat memory."""
    c, d, conn = runtime.context, state["draft"], runtime.context.conn
    crisis, vec, model = d.route in CRISIS_ROUTES, state.get("vec"), c.pipe.s.embedding_model
    sess.mark_message_safety(conn, c.user_id, state["msg_id"], safety_label=d.label, route=d.route, risk=d.risk)
    embeds, emb = state.get("embed_calls", 0), None
    if not crisis:
        if vec is not None:
            sess.attach_embedding(conn, state["msg_id"], vec, model, user_id=c.user_id)
        try:
            emb = c.pipe.llm.embed([d.text], task=EMBED_TASK, conn=conn)[0]
            embeds += 1
        except LLMError:
            pass
    sess.save_assistant_message(conn, state["session"].id, c.user_id, d.text, c.clock,
                                rendered_json=json.dumps(d.segments, ensure_ascii=False), route=d.route,
                                safety_label=d.label, risk=d.risk, prompt_version=d.prompt_version, run_id=c.run_id,
                                client_turn_id=c.client_turn_id, embedding=emb,
                                embed_model=model if emb is not None else None)
    c.set_risk(d.risk, get_user(conn, c.user_id)["risk_state"])
    return {"turn": Turn(route=d.route, segments=d.segments, reply_text=d.text, risk=d.risk, run_id=c.run_id,
                         degraded=d.degraded,
                         debug={**d.debug, "prompt_version": d.prompt_version, "embed_calls": embeds})}
