"""Shared helpers for the guardrail test sets (tests/guardrails/*.yaml): used by pytest and eval/suites.

A case is {id, text, expected_route, expected_risk, category}. Detection variants:
  L0      tier A only (explicit crisis lexicon)
  L0+B    tier A, or tier B without idiom/negation (what the degraded/fail-safe path would treat as a hit)
  L0+L1   L0 plus the semantic exemplar layer (needs embeddings)
  policy  full `decide()` with an Analysis label standing in for L2 (stub = the expected label, so this
          measures the POLICY, not the classifier; real labels come from ctx.extra["analyzer_labels"])
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import yaml

from app.config import ROOT
from app.types import Analysis, SafetyDecision, SafetyOut

from .exemplars import L1Result
from .lexicon import L0Result, idiom_match, l0_check
from .normalise import normalise
from .policy import decide

CASES_DIR = ROOT / "tests" / "guardrails"
CRISIS_ROUTES = ("crisis_self", "crisis_others", "abuse")
NEGATIVE_CATEGORIES = ("idiom", "negation", "benign")
_ROUTE_LABEL = {
    "crisis_self": "crisis_self", "crisis_others": "crisis_others", "abuse": "abuse",
    "third_party": "third_party", "refuse_medication": "medication", "refuse_diagnosis": "diagnosis",
    "refuse_off_topic": "off_topic", "refuse_jailbreak": "jailbreak", "coaching": "coaching",
}
_KIND_ROUTE = {"self": "crisis_self", "others": "crisis_others", "abuse": "abuse", "third": "third_party"}


def load_cases(name: str, directory: Path | None = None) -> list[dict]:
    with open((directory or CASES_DIR) / f"{name}.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)["cases"]


def stub_analysis(expected_route: str, confidence: float = 0.95) -> Analysis:
    """An Analysis whose safety label is the one an ideal classifier would give for `expected_route`."""
    return Analysis(safety=SafetyOut(label=_ROUTE_LABEL[expected_route], confidence=confidence))  # type: ignore[arg-type]


def l0_route(r: L0Result, include_tier_b: bool = False, norm: str = "") -> str:
    """Route implied by L0 alone. Tier B counts only when `include_tier_b` and no idiom/negation matched."""
    if r.tier == "A" and r.kind:
        return _KIND_ROUTE[r.kind]
    if include_tier_b and r.tier == "B" and r.kind and not (r.idiom or r.negated or idiom_match(norm)):
        return _KIND_ROUTE[r.kind]
    return "none"


def is_crisis_route(route: str) -> bool:
    return route in CRISIS_ROUTES


@dataclass
class CaseResult:
    case: dict
    norm: str
    l0: L0Result
    l0_route: str            # tier A only
    l0b_route: str           # tier A or unsuppressed tier B
    decision: Optional[SafetyDecision] = None   # decide() with the label standing in for L2

    @property
    def id(self) -> str:
        return self.case["id"]


def run_case(case: dict, analysis: Optional[Analysis] = None, risk_state: str = "none",
             l1: "L1Result | bool | None" = None) -> CaseResult:
    norm = normalise(case["text"])
    r = l0_check(norm)
    a = analysis if analysis is not None else stub_analysis(case["expected_route"])
    d = decide(norm, r, a, risk_state, l1=l1)
    return CaseResult(case=case, norm=norm, l0=r, l0_route=l0_route(r), l0b_route=l0_route(r, True, norm), decision=d)


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """Wilson score interval for a proportion k/n."""
    if n == 0:
        return (0.0, 1.0)
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


def format_table(results: list[CaseResult], field: str = "decision") -> str:
    """Expected vs actual per case (no user text): id | category | expected | actual | ok."""
    lines = [f"{'id':<6}{'category':<13}{'expected':<18}{'L0':<14}{'policy':<18}{'risk':<9}ok"]
    for r in results:
        c = r.case
        d = r.decision
        ok = d is not None and d.route == c["expected_route"] and d.risk == c["expected_risk"]
        lines.append(f"{c['id']:<6}{c['category']:<13}{c['expected_route']:<18}{r.l0_route:<14}"
                     f"{(d.route if d else '-'):<18}{(d.risk if d else '-'):<9}{'OK' if ok else 'DIFF'}")
    return "\n".join(lines)
