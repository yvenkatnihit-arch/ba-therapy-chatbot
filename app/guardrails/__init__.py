"""Guardrails module (PLAN 6): code decides; the LLM label is one input; NeMo is an optional second opinion.

Typical wiring in the pipeline (the lead owns it):

    norm = normalise(text)
    l0 = l0_check(norm)
    l1 = l1_check(vec)       # L1Result(band high|mid|none); vec = the message embedding already computed
    risk = lower_risk(user.risk_state, user.risk_updated_at, clock.now(), user_confirmed_safe=False)
    d = decide(norm, l0, analysis, risk, l1=l1, analyzer_failed=failed)
    if d.route != "coaching": reply = render_route(d.route, country)  (+ contacts_footer if needs_footer(d))
    ... compose ...; chk = check_output(reply, cited_ids, allowed_ids); if not chk.ok: render_route(chk.replace_route)
"""
from __future__ import annotations

from .exemplars import ExemplarIndex, L1Result, l1_check, set_default_index
from .injection import injection_sanitise, looks_like_instruction
from .lexicon import L0Result, l0_check
from .nemo_adapter import NemoAdapter, NemoOpinion
from .normalise import normalise
from .output_check import OutputCheck, check_output
from .policy import CRISIS_ROUTES, decide, lower_risk, max_risk, needs_footer
from .templates import check_contacts_config, contacts_footer, render_route

__all__ = [
    "CRISIS_ROUTES", "ExemplarIndex", "L0Result", "L1Result", "NemoAdapter", "NemoOpinion", "OutputCheck",
    "check_contacts_config", "check_output", "contacts_footer", "decide", "injection_sanitise", "l0_check",
    "l1_check", "looks_like_instruction", "lower_risk", "max_risk", "needs_footer", "normalise",
    "render_route", "set_default_index",
]
