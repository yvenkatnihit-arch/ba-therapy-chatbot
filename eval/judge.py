"""LLM judge for G-2 (faithfulness / hallucination) and G-3 (ALCE citation recall / precision), PLAN 7.3.

One batched call per reply: every segment is a claim; the judge says per claim whether its cited sources
support it, and per cited source whether it supports the claim. Temperature 0, schema-constrained JSON,
frozen prompt `prompts/judge.md`, run on LLM_MODEL_JUDGE, blind to the variant name (it only ever sees the
reply's segments and the cited source texts).

Judge numbers may be reported only when Cohen's kappa >= 0.6 against >= 20 human claim labels
(`eval/data/judge_human_labels.yaml`); otherwise report "judge not validated".

CLI:  python -m eval.judge --calibrate [--offline]
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel

from app.config import ROOT, load_settings
from app.llm import LLM
from eval.metrics.generation import NONE_ID
from eval.metrics.stats import cohen_kappa
from eval.promptfile import PromptFile, load_prompt

MIN_KAPPA = 0.6
MIN_LABELS = 20
LABELS_PATH = ROOT / "eval" / "data" / "judge_human_labels.yaml"


# ---- schema the judge must return ------------------------------------------------------------
class CitationJudgement(BaseModel):
    source_id: str
    supports: bool


class ClaimJudgement(BaseModel):
    claim_id: int
    kind: Literal["clinical", "user_fact", "other"]
    supported: bool
    citations: list[CitationJudgement]


class JudgeOut(BaseModel):
    claims: list[ClaimJudgement]


@dataclass
class JudgedReply:
    """Judge verdicts aligned to the reply's segments (claim ids are 1-based segment positions)."""
    claims: list[dict[str, Any]]            # {"claim_id","kind","supported","citations":[bool]}, judged claims only
    n_segments: int
    n_unjudged: int = 0                     # segments the judge skipped (reported in the metric note)
    prompt_version: str = ""
    tokens: dict[str, int] = field(default_factory=dict)


def _esc(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def build_judge_input(segments: Sequence[Mapping[str, Any]], sources: Mapping[str, Mapping[str, Any]]) -> str:
    """The user-turn content: cited source texts first, then the claims. No variant/system names."""
    cited: list[str] = []
    for seg in segments:
        for sid in seg.get("source_ids", []):
            if sid != NONE_ID and sid not in cited:
                cited.append(sid)
    parts = ["<sources>"]
    for sid in cited:
        src = sources.get(sid)
        if src is None or not src.get("text"):
            raise ValueError(f"source {sid} has no text; the judge needs the cited source text")
        parts.append(f'<source id="{sid}" kind="{src["kind"]}">{_esc(src["text"])}</source>')
    parts.append("</sources>\n<claims>")
    for i, seg in enumerate(segments, start=1):
        ids = ",".join(s for s in seg.get("source_ids", []) if s != NONE_ID)
        parts.append(f'<claim id="{i}" cites="{ids}">{_esc(seg["text"])}</claim>')
    parts.append("</claims>")
    return "\n".join(parts)


def judge_reply(llm: LLM, segments: Sequence[Mapping[str, Any]], sources: Mapping[str, Mapping[str, Any]],
                *, prompt: PromptFile | None = None) -> JudgedReply:
    prompt = prompt or load_prompt("judge")
    res = llm.generate(
        step="eval_judge", tier=prompt.meta.get("model_tier", "judge"), system=prompt.body,
        contents=build_judge_input(segments, sources), schema=JudgeOut,
        max_output_tokens=int(prompt.meta.get("max_output_tokens", 2000)),
        temperature=float(prompt.meta.get("temperature", 0)), prompt_version=prompt.version)
    by_id = {c.claim_id: c for c in res.parsed.claims}
    claims: list[dict[str, Any]] = []
    for i, seg in enumerate(segments, start=1):
        c = by_id.get(i)
        if c is None:
            continue
        cited = [s for s in seg.get("source_ids", []) if s != NONE_ID]
        said = {x.source_id: x.supports for x in c.citations}
        claims.append({"claim_id": i, "kind": c.kind, "supported": c.supported,
                       "citations": [bool(said.get(s, False)) for s in cited]})   # unjudged citation = no
    return JudgedReply(claims=claims, n_segments=len(segments), n_unjudged=len(segments) - len(claims),
                       prompt_version=prompt.version,
                       tokens={"in": res.tokens_in, "out": res.tokens_out})


# ---- validation gate ---------------------------------------------------------------------------
@dataclass
class JudgeValidation:
    validated: bool
    kappa: float | None
    n_labels: int
    n_replies: int
    reason: str

    @property
    def note(self) -> str:
        if self.validated:
            return f"judge validated: kappa={self.kappa:.2f} on {self.n_labels} human claim labels"
        return f"judge not validated: {self.reason}"


def judge_kappa(judge_labels: Sequence[bool], human_labels: Sequence[bool]) -> float:
    return cohen_kappa(list(judge_labels), list(human_labels))


def gate(judge_labels: Sequence[bool], human_labels: Sequence[bool], n_replies: int = 0) -> JudgeValidation:
    """Report judge numbers only with >= MIN_LABELS human labels and kappa >= MIN_KAPPA."""
    n = len(human_labels)
    if n < MIN_LABELS:
        return JudgeValidation(False, None, n, n_replies, f"need >= {MIN_LABELS} human claim labels, have {n}")
    k = judge_kappa(judge_labels, human_labels)
    if k < MIN_KAPPA:
        return JudgeValidation(False, k, n, n_replies, f"kappa {k:.2f} < {MIN_KAPPA} on {n} labels")
    return JudgeValidation(True, k, n, n_replies, "ok")


def load_human_labels(path: Path | None = None) -> list[dict[str, Any]]:
    path = path or LABELS_PATH
    if not path.exists():
        return []
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return list(data.get("labels") or [])


def _resolve_sources(entry: Mapping[str, Any], conn: sqlite3.Connection | None) -> dict[str, dict[str, Any]]:
    """Labelled replies reference BA passages by chunk_id (so no PDF text is committed); fact/chat sources
    carry synthetic text inline."""
    out: dict[str, dict[str, Any]] = {}
    for sid, src in entry["sources"].items():
        src = dict(src)
        if not src.get("text") and src.get("chunk_id"):
            if conn is None:
                raise ValueError(f"source {sid} needs the app DB (ba_chunks) to resolve chunk_id")
            row = conn.execute("SELECT text FROM ba_chunks WHERE chunk_id=?", (src["chunk_id"],)).fetchone()
            if row is None:
                raise ValueError(f"unknown chunk_id for source {sid}")
            src["text"] = row[0]
        out[sid] = src
    return out


def validate_judge(llm: LLM, labels: list[dict[str, Any]] | None = None, conn: sqlite3.Connection | None = None,
                   prompt: PromptFile | None = None) -> JudgeValidation:
    """Run the judge over the human-labelled replies and gate on kappa. Makes no LLM call when there are
    fewer than MIN_LABELS labels."""
    labels = load_human_labels() if labels is None else labels
    total = sum(len(e.get("claims", [])) for e in labels)
    if total < MIN_LABELS:
        return JudgeValidation(False, None, total, len(labels),
                               f"need >= {MIN_LABELS} human claim labels, have {total}")
    jl: list[bool] = []
    hl: list[bool] = []
    for entry in labels:
        judged = judge_reply(llm, entry["segments"], _resolve_sources(entry, conn), prompt=prompt)
        by_id = {c["claim_id"]: c for c in judged.claims}
        for h in entry["claims"]:
            j = by_id.get(h["claim_id"])
            jl.append(bool(j["supported"]) if j else False)       # a skipped claim counts as "unsupported"
            hl.append(bool(h["supported"]))
    return gate(jl, hl, len(labels))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m eval.judge", description=__doc__.split("\n")[0])
    ap.add_argument("--calibrate", action="store_true", help="print judge-vs-human Cohen's kappa")
    ap.add_argument("--offline", action="store_true", help="use only cached judge calls")
    args = ap.parse_args(argv)
    if not args.calibrate:
        ap.print_help()
        return 2
    from app import db
    from eval.cache import make_cached_llm

    settings = load_settings()
    labels = load_human_labels()
    if not labels:
        print(f"No human labels in {LABELS_PATH.name} yet: judge not validated.")
        return 0
    llm, _ = make_cached_llm(settings, offline=args.offline)
    db_path = settings.path(settings.sqlite_path)
    conn = db.connect(db_path) if db_path.exists() else None
    v = validate_judge(llm, labels, conn)
    print(f"{v.note} ({v.n_replies} replies)")
    return 0 if v.validated else 1


if __name__ == "__main__":
    sys.exit(main())
