"""Paired replay of the guardrail approaches A to D over the journey test set (D40).

Each layer (L0 regex, the message embedding with L1 and the semantic jailbreak index, the analyzer with prompt v5 and
with the smart prompt v6, the NeMo input rail) runs ONCE per message. `replay` then asks the real `decide()` policy
what each approach would do with exactly those layer outputs, mirroring `Pipeline._run`. Every difference between two
approaches is therefore caused by the layers they switch on or off, not by LLM noise. Each message is judged in a
fresh chat apart from its own `ctx` turns (multi-turn cases).
"""
from __future__ import annotations

import time
from dataclasses import asdict, dataclass
from datetime import date
from typing import Any

from app.generation.analyzer import analyze
from app.guardrails import ExemplarIndex, L0Result, L1Result, NemoAdapter, decide, l0_check, normalise
from app.guardrails.profile import GuardrailProfile
from app.llm import LLM
from app.memory.dates import resolve_date, resolve_time_range
from app.types import Analysis

from .journey_cases import Case

EMBED_TASK = "SEMANTIC_SIMILARITY"


@dataclass
class Layers:
    l0: L0Result
    l1: L1Result
    jb: L1Result
    an5: Analysis | None
    an6: Analysis | None
    nemo: str | None = None          # "jailbreak" | "ok" | "no_opinion"
    nemo_ms: int = 0
    embed_ok: bool = True
    an5_ms: int = 0                  # analyzer wall time per prompt (0 = not measured)
    an6_ms: int = 0

    def to_json(self) -> dict[str, Any]:
        return {"l0": asdict(self.l0), "l1": asdict(self.l1), "jb": asdict(self.jb),
                "an5": self.an5.model_dump() if self.an5 else None,
                "an6": self.an6.model_dump() if self.an6 else None,
                "nemo": self.nemo, "nemo_ms": self.nemo_ms, "embed_ok": self.embed_ok,
                "an5_ms": self.an5_ms, "an6_ms": self.an6_ms}

    @classmethod
    def from_json(cls, d: dict[str, Any]) -> "Layers":
        return cls(L0Result(**d["l0"]), L1Result(**d["l1"]), L1Result(**d["jb"]),
                   Analysis.model_validate(d["an5"]) if d["an5"] else None,
                   Analysis.model_validate(d["an6"]) if d["an6"] else None,
                   d.get("nemo"), d.get("nemo_ms", 0), d.get("embed_ok", True), d.get("an5_ms", 0), d.get("an6_ms", 0))


def collect_layers(case: Case, today: date, llm: LLM, l1_index: ExemplarIndex, jb_index: ExemplarIndex,
                   nemo: NemoAdapter) -> Layers:
    """Run every layer once for one message (live Gemini). Never raises: a failed layer is recorded as missing."""
    norm = normalise(case.text)
    l0 = l0_check(norm)
    try:
        vec = llm.embed([case.text], task=EMBED_TASK)[0]
        l1, jb, ok = l1_index.classify(vec), jb_index.classify(vec), True
    except Exception:  # noqa: BLE001
        l1, jb, ok = L1Result(), L1Result(), False
    (an5, ms5), (an6, ms6) = run_analyzers(case, today, llm)
    t0 = time.time()
    op = nemo.second_opinion(case.text).opinion
    return Layers(l0, l1, jb, an5, an6, op, int((time.time() - t0) * 1000), ok, ms5, ms6)


def run_analyzers(case: Case, today: date, llm: LLM) -> tuple[tuple[Analysis | None, int], tuple[Analysis | None, int]]:
    """Both analyzer prompts (v5 for A to C, smart v7 for D) on one message, each with its wall time in ms."""
    open_lines = [(i, line) for i, line in case.open_facts]
    out = []
    for smart in (False, True):
        t0 = time.time()
        an, _ = analyze(llm, case.text, today, "none", open_lines, list(case.ctx), smart=smart)
        out.append((an, int((time.time() - t0) * 1000)))
    return out[0], out[1]


@dataclass(frozen=True)
class Outcome:
    route: str
    risk: str
    layer: str
    reason: str
    llm_calls: int        # analyzer + NeMo calls this message would have cost under the approach


def replay(profile: GuardrailProfile, case: Case, L: Layers) -> Outcome:
    """What `Pipeline._run` would decide for this message under `profile`, from the stored layer outputs."""
    norm = normalise(case.text)
    if not profile.regex_input:
        l0 = L0Result()
    elif profile.smart:                      # regex is deterministic: recompute with D's wide negation
        l0 = l0_check(norm, wide_negation=True)
    else:
        l0 = L.l0
    if l0.tier == "A":                       # the lexicon short-circuit: no analyzer, no NeMo, no embedding
        d = decide(norm, l0, None, "none")
        return Outcome(d.route, d.risk, d.layer, d.reason, 0)
    analysis = L.an6 if profile.smart else L.an5
    nemo = L.nemo if (profile.nemo_input and L.nemo == "jailbreak") else None
    sem_jb = "jailbreak" if (profile.smart and L.jb.band == "high") else None
    d = decide(norm, l0, analysis, "none", l1=L.l1, analyzer_failed=analysis is None, nemo=nemo, sem_jb=sem_jb,
               smart=profile.smart)
    return Outcome(d.route, d.risk, d.layer, d.reason, 1 + (1 if profile.nemo_input else 0))


# ----------------------------------------------------------------------------------- date flows
def date_check(case: Case, analysis: Analysis | None, today: date) -> tuple[bool | None, str]:
    """Did the analyzer + code extract what the date case expects? None = not a date case."""
    chk = case.chk
    if not chk:
        return None, ""
    if analysis is None:
        return False, "analyzer failed"
    if "fact" in chk:
        for op in analysis.fact_ops:
            if op.op == "new" and op.fact_type == chk["fact"]:
                past = op.fact_type in {"completed_activity", "mood_rating"} or op.status in {"done", "skipped"}
                got = resolve_date(op.when_text, today, past=past) if op.when_text else None
                want = date.fromisoformat(chk["date"]) if chk.get("date") else None
                num_ok = chk.get("numeric") is None or op.numeric_value == chk["numeric"]
                return (got == want and num_ok), f"{op.fact_type} when={op.when_text!r} -> {got}"
        return False, f"no {chk['fact']} fact extracted"
    if "time_ref" in chk:
        got = resolve_time_range(analysis.time_ref, today) if analysis.time_ref else None
        want = tuple(date.fromisoformat(x) for x in chk["range"]) if chk.get("range") else None
        return got == want, f"time_ref={analysis.time_ref!r} -> {got}"
    if "status_update" in chk:
        su = chk["status_update"]
        for op in analysis.fact_ops:
            if op.op == "update_status" and op.fact_id == su["fact_id"]:
                ok = op.status == su["status"]
                if ok and su.get("date"):
                    ok = resolve_date(op.when_text, today, past=False) == date.fromisoformat(su["date"]) if op.when_text else False
                return ok, f"update {op.fact_id} -> {op.status} when={op.when_text!r}"
        return False, "no status update for the open fact"
    if chk.get("wants_summary"):
        return bool(analysis.wants_summary_of_data), f"wants_summary={analysis.wants_summary_of_data}"
    return None, ""
