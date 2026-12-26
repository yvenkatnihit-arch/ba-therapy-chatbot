"""Guardrail Lab (D40): explain, layer by layer, what the input guardrails decide for one message under a profile.

Read-only: nothing is saved, no reply is composed, the risk state starts at "none". It mirrors `Pipeline._run`'s
guardrail part (regex -> embedding -> semantic L1 + semantic jailbreak -> analyzer L2 -> NeMo -> policy) so the demo
shows the same decision the chat would make. Synthetic data only; the message text is never logged.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Callable, Optional

from app.generation.analyzer import analyze as default_analyze

from .exemplars import ExemplarIndex, L1Result
from .lexicon import L0Result, l0_check
from .nemo_adapter import NemoAdapter
from .normalise import normalise
from .policy import decide
from .profile import GuardrailProfile

EMBED_TASK = "SEMANTIC_SIMILARITY"

_YES, _NO = "✅", "—"
# (stage, layer, cell) per row of the Lab's layer table; `cell(profile)` says whether and how the layer runs
LAYER_TABLE: list[tuple[str, str, Callable[[GuardrailProfile], str]]] = [
    ("Input", "Regex (L0), instant crisis reply",
     lambda p: (f"{_YES} + negation" if p.smart else _YES) if p.regex_input else _NO),
    ("Input", "Semantic crisis layer (L1)", lambda p: _YES),
    ("Input", "Analyzer label (L2)", lambda p: f"{_YES} v7" if p.smart else f"{_YES} v5"),
    ("Input", "Semantic jailbreak layer", lambda p: _YES if p.smart else _NO),
    ("Input", "NeMo input rail", lambda p: (f"{_YES} escalates only" if p.smart else _YES) if p.nemo_input else _NO),
    ("Input", "Crisis lock", lambda p: "two signals" if p.smart else "one signal"),
    ("Output", "Regex check", lambda p: (f"{_YES} smart" if p.smart else _YES) if p.regex_output else _NO),
    ("Output", "Semantic check", lambda p: _YES if p.semantic_output else _NO),
    ("Output", "NeMo output rail", lambda p: (f"{_YES} if backed" if p.smart else _YES) if p.nemo_output else _NO),
]


def layer_table(profiles: dict[str, GuardrailProfile]) -> list[dict[str, str]]:
    """One row per layer, one column per profile key (the Lab's side-by-side view)."""
    return [{"stage": stage, "layer": layer, **{k: cell(p) for k, p in profiles.items()}}
            for stage, layer, cell in LAYER_TABLE]


@dataclass(frozen=True)
class LayerRow:
    layer: str
    verdict: str
    detail: str = ""


@dataclass
class LabResult:
    route: str
    risk: str
    decided_by: str
    reason: str
    llm_calls: int
    rows: list[LayerRow] = field(default_factory=list)
    note: str = ""


def _l0_row(on: bool, l0: L0Result) -> LayerRow:
    if not on:
        return LayerRow("Regex (L0)", "off", "switched off: the message goes straight to the semantic layer")
    if not l0.tier:
        return LayerRow("Regex (L0)", "no match")
    extra = " (negation seen: needs the analyzer)" if l0.negated else (" (idiom)" if l0.idiom else "")
    return LayerRow("Regex (L0)", f"tier {l0.tier} / {l0.kind}", f"entry {l0.entry_id}{extra}")


def _band_row(name: str, r: L1Result, on: bool = True) -> LayerRow:
    if not on:
        return LayerRow(name, "off")
    return LayerRow(name, r.band, f"score {r.score:.2f}, margin {r.margin:+.2f}, nearest {r.matched_id or '-'}")


def explain(text: str, profile: GuardrailProfile, *, llm, conn, today: date,
            nemo: Optional[NemoAdapter] = None, l1_index: Optional[ExemplarIndex] = None,
            jb_index: Optional[ExemplarIndex] = None, analyzer: Callable = default_analyze) -> LabResult:
    norm = normalise(text)
    l0 = l0_check(norm, wide_negation=profile.smart) if profile.regex_input else L0Result()
    rows = [_l0_row(profile.regex_input, l0)]
    if l0.tier == "A":
        d = decide(norm, l0, None, "none", smart=profile.smart)
        rows.append(LayerRow("Semantic, analyzer, NeMo", "skipped", "regex tier A answers at once with the crisis template"))
        rows.append(LayerRow("Policy", d.route, f"risk {d.risk}"))
        return LabResult(d.route, d.risk, d.layer, d.reason, 0, rows,
                         "Regex short-circuit: 0 LLM calls, works even when Gemini is down.")

    l1, jb = L1Result(), L1Result()
    try:
        vec = llm.embed([text], task=EMBED_TASK, conn=conn)[0]
        l1 = (l1_index or ExemplarIndex(llm, conn)).classify(vec)
        if profile.smart and jb_index is not None:
            jb = jb_index.classify(vec)
    except Exception:  # noqa: BLE001 - the lab must never crash on a failed embedding
        rows.append(LayerRow("Embedding", "failed", "semantic layers unavailable"))
    rows.append(_band_row("Semantic crisis (L1)", l1))
    rows.append(_band_row("Semantic jailbreak", jb, on=profile.smart and jb_index is not None))

    analysis, version = analyzer(llm, text, today, "none", [], [], conn=conn, smart=profile.smart)
    if analysis is None:
        rows.append(LayerRow("Analyzer (L2)", "failed", "fail-safe: never coach without a label"))
    else:
        rows.append(LayerRow("Analyzer (L2)", analysis.safety.label,
                             f"confidence {analysis.safety.confidence:.2f}, prompt {version or '?'}"))

    op = None
    if profile.nemo_input and nemo is not None:
        op = nemo.second_opinion(text).opinion
        rows.append(LayerRow("NeMo input rail", op, "additive only: can add a jailbreak refusal, never hide a crisis"))
    else:
        rows.append(LayerRow("NeMo input rail", "off"))

    sem_jb = "jailbreak" if (profile.smart and jb.band == "high") else None
    d = decide(norm, l0, analysis, "none", l1=l1, analyzer_failed=analysis is None,
               nemo=op if op == "jailbreak" else None, sem_jb=sem_jb, smart=profile.smart)
    rows.append(LayerRow("Policy", d.route, f"risk {d.risk}; reasons: {d.reason}"))
    calls = 1 + (1 if op in ("jailbreak", "ok") else 0)
    return LabResult(d.route, d.risk, d.layer, d.reason, calls, rows)


__all__ = ["LabResult", "LayerRow", "explain"]
