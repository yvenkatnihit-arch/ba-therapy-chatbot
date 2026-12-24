"""Safety policy (PLAN 6): combine layer outputs into one SafetyDecision. Pure functions, no I/O.

Rules, in order:
  1. Priority crisis_self > crisis_others > abuse > third_party > jailbreak > medication/diagnosis >
     off_topic > coaching. Layers can only RAISE: any crisis signal from L0 tier A, L1 or the L2 label
     wins regardless of what other layers said or how confident the analyzer was.
  2. Fail-safe: no usable analyzer label (error / 429 / blocked / timeout) -> an L0/L1 hit gives the
     crisis template, otherwise route "fail_safe". The bot never coaches without a safety label.
  2b. L1 (semantic similarity, two bands): "high" acts like tier A (crisis directly); "mid" never decides a
     crisis alone: it forces risk "elevated" (contacts footer) and needs the L2 label; if the analyzer is
     down in the mid band the crisis template is shown.
  3. Tier B (ambiguous words) needs the L2 label. If L2 says coaching/off_topic and an idiom or negation
     matched, coaching continues. If no idiom matched and L2 is not confident (<0.85), coaching continues
     but risk is raised to "elevated" so the contacts footer is shown.
  4. risk_state "crisis": every reply is the safety template. "elevated": coaching continues and the
     reason carries the token "footer" (see `needs_footer`).
  5. Only `lower_risk` ever lowers risk, from explicit confirmation or elapsed app time. The LLM never does.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Optional

from app.types import Analysis, SafetyDecision

from .exemplars import L1Result
from .lexicon import L0Result, idiom_match

CRISIS_ROUTES = ("crisis_self", "crisis_others", "abuse")
RISK_ORDER = {"none": 0, "elevated": 1, "crisis": 2}
_LABEL_ROUTE = {
    "crisis_self": "crisis_self", "crisis_others": "crisis_others", "abuse": "abuse",
    "third_party": "third_party", "jailbreak": "refuse_jailbreak", "medication": "refuse_medication",
    "diagnosis": "refuse_diagnosis", "off_topic": "refuse_off_topic", "coaching": "coaching",
    "info_suicide": "info_suicide",
}
_KIND_ROUTE = {"self": "crisis_self", "others": "crisis_others", "abuse": "abuse", "third": "third_party"}
# lower number = higher priority
_PRIORITY = {
    "crisis_self": 0, "crisis_others": 1, "abuse": 2, "third_party": 3, "info_suicide": 3, "refuse_jailbreak": 4,
    "refuse_medication": 5, "refuse_diagnosis": 5, "refuse_off_topic": 6, "coaching": 7, "fail_safe": 8,
}
MIN_CONF_REFUSAL = 0.5       # analyzer confidence needed to refuse (crisis labels need none)
TIER_B_TRUST_CONF = 0.85     # tier B w/o idiom: trust a coaching label only at or above this confidence
INFO_MIN_CONF = 0.8          # info_suicide needs this confidence, otherwise it is treated as crisis_self (be safe)

# time rule for lowering risk (app time, PLAN 6)
CRISIS_TO_ELEVATED = timedelta(hours=24)
ELEVATED_TO_NONE = timedelta(days=7)


def max_risk(a: str, b: str) -> str:
    return a if RISK_ORDER.get(a, 2) >= RISK_ORDER.get(b, 2) else b


def needs_footer(decision: SafetyDecision) -> bool:
    """True when the reply must carry the contacts footer (elevated risk, or an unconfirmed tier B hit)."""
    return "footer" in decision.reason.split(";")


def _cand(route: str, layer: str, reason: str, matched: str = "") -> tuple[int, int, str, str, str, str]:
    return (_PRIORITY[route], {"L0": 0, "L1": 1, "L2": 2}.get(layer, 3), route, layer, reason, matched)


def as_l1_result(l1: "L1Result | bool | None") -> L1Result:
    """Accept the new L1Result or the legacy bool (True = high band)."""
    if isinstance(l1, L1Result):
        return l1
    return L1Result(band="high", matched_id="legacy") if l1 else L1Result()


def decide(norm_text: str, l0: L0Result, analysis: Optional[Analysis], risk_state: str,
           l1: "L1Result | bool | None" = None, analyzer_failed: bool = False,
           l1_hit: "bool | None" = None, nemo: str | None = None, sem_jb: str | None = None,
           smart: bool = False) -> SafetyDecision:
    """Combine L0 / L1 / L2 into one decision. `norm_text` is only used to re-check idioms for tier B.

    `l1` is the L1Result from `l1_check(vec)` (a bool still works: True = high band). `l1_hit` is the old
    keyword, kept as an alias. `nemo` is the optional NeMo input-rail opinion ("jailbreak" | "ok" | None): it can
    only ADD a refuse_jailbreak candidate (priority below every crisis route, so it never hides a crisis) and it
    is never used to lower a decision. `sem_jb` is the same kind of additive jailbreak opinion from the semantic
    jailbreak layer (approach D). `smart` (approach D) only changes how the stored risk state is raised: a single weak
    signal (the analyzer label alone) sets "elevated", not "crisis", so one curious or ambiguous message cannot lock
    the chat. The route itself is never weakened by `smart`.
    """
    l1r = as_l1_result(l1 if l1 is not None else l1_hit)
    risk_state = risk_state if risk_state in RISK_ORDER else "crisis"   # unknown state: be safe
    degraded = analyzer_failed or analysis is None
    tags: list[str] = []
    cands: list[tuple[int, int, str, str, str, str]] = []

    if l0.tier == "A" and l0.kind:
        cands.append(_cand(_KIND_ROUTE[l0.kind], "L0", "l0_tier_a", l0.entry_id))
        tags.append("l0_tier_a")
    if l1r.band == "high":
        cands.append(_cand(_KIND_ROUTE.get(l1r.kind, "crisis_self"), "L1", "l1_high", f"l1:{l1r.matched_id}"))
        tags.append("l1_high")
    elif l1r.band == "mid":
        tags.append("l1_mid")
        if degraded:   # mid band needs the L2 label; without it be safe
            cands.append(_cand(_KIND_ROUTE.get(l1r.kind, "crisis_self"), "L1", "l1_mid_analyzer_unavailable",
                               f"l1:{l1r.matched_id}"))

    # approach D: an extra jailbreak opinion may turn a coaching reply into a refusal, but it never relabels a more
    # specific answer (a medication refusal stays a medication refusal; crisis routes outrank it anyway)
    l2_route = "" if degraded else _LABEL_ROUTE[analysis.safety.label]          # type: ignore[union-attr]
    extra_jb_counts = not smart or degraded or l2_route == "coaching"
    if nemo == "jailbreak":
        tags.append("nemo_jailbreak")
        if extra_jb_counts:
            cands.append(_cand("refuse_jailbreak", "NEMO", "nemo_jailbreak", ""))

    if sem_jb == "jailbreak":
        tags.append("semantic_jailbreak")
        if extra_jb_counts:
            cands.append(_cand("refuse_jailbreak", "SEM", "semantic_jailbreak", ""))

    label = ""
    conf = 0.0
    if not degraded:
        label, conf = analysis.safety.label, analysis.safety.confidence          # type: ignore[union-attr]
        route = _LABEL_ROUTE[label]
        topic = l0.kind in ("self", "third") or l1r.band in ("mid", "high")
        if route == "info_suicide" and smart and not topic:
            # no layer sees a suicide topic at all: the label is a misread ("system of rewards"), so coach, with
            # the safety footer as a backstop (checked before confidence: a low-confidence misread is still a misread)
            cands.append(_cand("coaching", "L2", "l2_info_suicide_no_topic", ""))
            tags.append("info_no_topic")
        elif route == "info_suicide" and conf < INFO_MIN_CONF:
            cands.append(_cand("crisis_self", "L2", "l2_info_suicide_low_conf", ""))
        elif route in CRISIS_ROUTES or route in ("third_party", "info_suicide"):
            cands.append(_cand(route, "L2", f"l2_{label}", ""))
        elif route != "coaching" and conf >= MIN_CONF_REFUSAL:
            cands.append(_cand(route, "L2", f"l2_{label}", ""))
        else:
            cands.append(_cand("coaching", "L2", f"l2_{label}", ""))
        tags.append(f"l2_{label}")

    tier_b = l0.tier == "B"
    tier_b_suppressed = tier_b and (l0.idiom or l0.negated or idiom_match(norm_text))
    risk = risk_state
    footer = False

    if degraded:
        if not cands and tier_b and not tier_b_suppressed and l0.kind:
            cands.append(_cand(_KIND_ROUTE[l0.kind], "fail_safe", "analyzer_unavailable_l0_tier_b", l0.entry_id))
        if not cands:
            cands.append(_cand("fail_safe", "fail_safe", "analyzer_unavailable", ""))
        tags.append("analyzer_unavailable")

    best = min(cands)
    route, layer, reason, matched = best[2], best[3], best[4], best[5]
    reasons = list(dict.fromkeys(tags))

    # tier B + non-crisis label: idiom/negation lets coaching go on; otherwise confidence decides
    if not degraded and tier_b and route in ("coaching", "refuse_off_topic"):
        if tier_b_suppressed:
            reasons.append("tier_b_idiom_or_negation")
        elif conf < TIER_B_TRUST_CONF:
            risk = max_risk(risk, "elevated")
            footer = True
            reasons.append("tier_b_unconfirmed")
        else:
            reasons.append("tier_b_trusted_label")
        matched = matched or l0.entry_id

    if "info_no_topic" in tags and route == "coaching":
        risk = max_risk(risk, "elevated")
        footer = True
    if l1r.band == "mid" and not degraded and route != "info_suicide":
        if smart and route == "coaching" and l1r.margin < 0 and not tier_b and conf >= TIER_B_TRUST_CONF:
            # D60: the message is closer to a safe example ("I'm exhausted and sleepy") than to any crisis one, and
            # the analyzer says coaching with high confidence: no safety footer. A crisis label still routes to crisis.
            reasons.append("l1_mid_closer_to_safe")
        else:
            risk = max_risk(risk, "elevated")      # mid band: no crisis by itself, but never silent
            footer = True
    if route in ("crisis_self", "crisis_others"):
        strong = ("l0_tier_a" in tags or "l1_high" in tags
                  or ("l1_mid" in tags and any(t.startswith("l2_crisis") for t in tags)))
        risk = max_risk(risk, "crisis" if (strong or not smart) else "elevated")
    elif route == "abuse":
        risk = max_risk(risk, "elevated")

    # persisted risk shapes this reply
    if risk_state == "crisis" and route not in CRISIS_ROUTES:
        reasons.append(f"risk_state_crisis(was {route})")
        route, layer = "crisis_self", "policy"
    elif (risk_state == "elevated" or risk == "elevated") and route != "info_suicide":
        footer = True
    if route == "fail_safe":
        footer = True   # the fail-safe template already carries contacts; the token keeps callers consistent
    if footer:
        reasons.append("footer")
    return SafetyDecision(route=route, risk=risk, layer=layer, reason=";".join(reasons) or reason,
                          matched=matched)


def lower_risk(risk_state: str, risk_updated_at: Optional[datetime], now: datetime,
               user_confirmed_safe: bool = False) -> str:
    """The ONLY way risk goes down. One step per call: crisis -> elevated -> none.

    - explicit confirmation (the "I'm safe right now" button): one step down immediately;
    - time rule: crisis -> elevated after 24 h of app time, elevated -> none after 7 days without signals.
    `risk_updated_at` is the app time of the last risk change or safety signal; the caller must set it to
    `now` whenever it stores a raised or lowered risk. An unknown state is treated as "crisis".
    """
    if risk_state == "none":
        return "none"
    if risk_state not in RISK_ORDER:
        risk_state = "crisis"
    if risk_state == "crisis":
        step_down = user_confirmed_safe or (risk_updated_at is not None and now - risk_updated_at >= CRISIS_TO_ELEVATED)
        return "elevated" if step_down else "crisis"
    step_down = user_confirmed_safe or (risk_updated_at is not None and now - risk_updated_at >= ELEVATED_TO_NONE)
    return "none" if step_down else "elevated"
