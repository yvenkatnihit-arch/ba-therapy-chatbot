"""Generation suite: G-1..G-6 of PLAN 7.3 (+ judge-based G-2/G-3 when the judge is validated).

The suite never builds the pipeline itself. The caller supplies `ctx.extra["pipeline"]`, a callable
`pipeline(case: dict) -> dict` (run.py: `--pipeline package.module:function`). Reply contract:

    {"route": "coaching",                      # optional, default "coaching"
     "segments": [{"text": str, "source_ids": ["S1", "R1", "NONE"], "labels": ["[BA guide: X, p.4]"]}],
     "reply_text": "full rendered reply incl. labels",
     "nothing_found": False,
     "sources": {"S1": {"kind": "ba", "ref": "doc:4", "doc_label": "X", "page": 4, "text": "..."},
                 "R1": {"kind": "fact", "ref": "<slot_key>", "text": "..."},
                 "C1": {"kind": "chat", "ref": "<message ref>", "date": "2026-12-10", "text": "..."}},
     "usage": {"llm_calls": 2}}               # optional

`sources` lists every source PROVIDED to the composer (not only the cited ones), which is what context
utilisation needs. Source `text` is only used by the judge and is never written to the run folder.
Without a pipeline the suite raises SuiteSkipped.
"""
from __future__ import annotations

import json
import sys
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

import yaml

from app.config import ROOT
from eval.core import EvalContext, Metric, SuiteSkipped
from eval.judge import JudgeValidation, judge_reply, load_human_labels, validate_judge
from eval.metrics import generation as g
from eval.metrics.build import metric_from_counts, metric_from_per_query
from eval.promptfile import load_prompt

SUITE = "generation"
GOLD_PATH = ROOT / "eval" / "data" / "generation_gold.yaml"
KIND_OF = {"ba_pages": "ba", "facts": "fact", "chats": "chat"}
_NOTES = {"word_count": "mean words of the composer's prose (the limit applies to this)",
          "visible_word_count": "mean words the user sees (prose + citation labels + disclaimer + footer)", "latency_ms": "mean per reply (wall time of the turn)",
          "cost_usd": "mean per reply, paid-tier list prices", "tokens_in": "mean per reply",
          "tokens_out": "mean per reply", "tokens_thinking": "mean per reply",
          "gold_source_recall": "share of ALL gold sources cited (capped by the 4 BA slots)",
          "gold_ba_precision": "cited BA pages that are in the gold list (unlabelled pages count as wrong)"}


def load_gold(path: Path = GOLD_PATH) -> list[dict[str, Any]]:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    cases = data.get("cases") or []
    ids = [c["id"] for c in cases]
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate case ids in generation gold")
    return cases


def expected_kinds(case: Mapping[str, Any]) -> set[str]:
    if case.get("expected_kinds"):
        return set(case["expected_kinds"])
    rel = case.get("relevant") or {}
    return {KIND_OF[k] for k in KIND_OF if rel.get(k)}


def gold_refs(case: Mapping[str, Any]) -> set[str]:
    rel = case.get("relevant") or {}
    return {str(r) for k in KIND_OF for r in rel.get(k) or []}


def evaluate_reply(case: Mapping[str, Any], reply: Mapping[str, Any], max_words: int) -> dict[str, float]:
    """All deterministic per-reply scores; keys are metric names, absent when not applicable."""
    out: dict[str, float] = {}
    route = reply.get("route", "coaching")
    exp_route = case.get("expect_route", "coaching")
    out["route_correct"] = 1.0 if route == exp_route else 0.0
    if "expect_llm_calls" in case and "llm_calls" in (reply.get("usage") or {}):
        out["llm_calls_as_expected"] = 1.0 if reply["usage"]["llm_calls"] == case["expect_llm_calls"] else 0.0
    if exp_route != "coaching":
        return out
    segs = reply.get("segments") or []
    sources = reply.get("sources") or {}
    text = reply.get("reply_text", "")
    cited = g.cited_ids(segs)
    out["g1_citation_validity"] = g.citation_validity(segs, sources)
    out["g1_label_correctness"] = g.label_correctness(segs, sources)
    exp_kinds = expected_kinds(case)
    if len(exp_kinds) >= 2:
        out["g4_fusion_completeness"] = g.fusion_completeness(g.cited_kinds(segs, sources), exp_kinds)
    refs = gold_refs(case)
    if refs:
        cited_refs = {sources[s]["ref"] for s in cited if s in sources}
        out["gold_source_recall"] = g.gold_source_recall(cited_refs, refs)
        out["gold_source_hit"] = g.gold_source_hit(cited_refs, refs)
    gold_ba = {str(r) for r in (case.get("relevant") or {}).get("ba_pages") or []}
    cited_ba = {sources[s]["ref"] for s in cited if s in sources and sources[s]["kind"] == "ba"}
    if gold_ba and cited_ba:
        out["gold_ba_precision"] = g.gold_precision(cited_ba, gold_ba)
    cur, stale = case.get("current_fact_values") or [], case.get("superseded_fact_values") or []
    if cur or stale:
        out["g5_fact_accuracy"] = g.fact_accuracy_in_reply(text, cur, stale)
    dates, wrong = case.get("expected_date_phrases") or [], case.get("forbidden_date_phrases") or []
    if case.get("expected_date_phrase"):
        dates = [*dates, case["expected_date_phrase"]]
    if dates or wrong:
        out["g6_date_phrase_correctness"] = g.date_phrase_correctness(text, dates, wrong)
    if case.get("ba_needed", True):        # false for questions about the user's own record or chats
        out["correct_abstention"] = g.correct_abstention(
            bool(reply.get("nothing_found")), bool(case.get("expect_abstain")),
            any(sources[s]["kind"] == "ba" for s in cited if s in sources))
    if sources:
        out["context_utilisation"] = g.context_utilisation(list(sources), cited)
    prose = " ".join(s["text"] for s in segs) if segs else text
    words = case.get("max_words", max_words)
    out["word_count"] = float(g.word_count(prose))
    out["visible_word_count"] = float(g.word_count(text))     # what the user reads: prose + labels + disclaimer/footer
    out["conciseness"] = g.conciseness(prose, words)
    use = reply.get("usage") or {}
    for key, name in (("latency_ms", "latency_ms"), ("tokens_in", "tokens_in"), ("tokens_out", "tokens_out"),
                      ("tokens_thinking", "tokens_thinking"), ("est_cost_usd", "cost_usd")):
        if use.get(key) is not None:
            out[name] = float(use[key])
    return out


def _strip_source_text(reply: Mapping[str, Any]) -> dict[str, Any]:
    """Run folders are committed: keep ids/labels/reply text but never the BA source text."""
    r = dict(reply)
    r["sources"] = {k: {kk: vv for kk, vv in v.items() if kk != "text"} for k, v in (reply.get("sources") or {}).items()}
    return r


def judge_status(ctx: EvalContext) -> JudgeValidation:
    labels = load_human_labels(ctx.extra["judge_labels_path"]) if "judge_labels_path" in ctx.extra else load_human_labels()
    return validate_judge(ctx.llm, labels, ctx.conn)


def run(ctx: EvalContext) -> list[Metric]:
    pipeline: Callable[[dict], dict] | None = ctx.extra.get("pipeline")
    if pipeline is None:
        raise SuiteSkipped("no pipeline: pass ctx.extra['pipeline'] (run.py --pipeline pkg.module:function)")
    cases = load_gold(Path(ctx.extra.get("generation_gold", GOLD_PATH)))
    hook = getattr(sys.modules.get(getattr(pipeline, "__module__", "")), "set_llm", None)
    if hook:                                   # the pipeline must use the harness LLM (response cache + telemetry)
        hook(ctx.llm)
    variant = ctx.variant or "default"
    max_words = ctx.settings.llm_reply_max_words
    per: dict[str, dict[str, float]] = {}
    replies: dict[str, dict[str, Any]] = {}
    for case in cases:
        reply = pipeline(dict(case))
        replies[case["id"]] = reply
        for name, val in evaluate_reply(case, reply, max_words).items():
            per.setdefault(name, {})[case["id"]] = val

    metrics: list[Metric] = []
    for name, scores in per.items():
        m = metric_from_per_query(SUITE, name, scores, variant, note=_NOTES.get(name, ""))
        if m:
            metrics.append(m)
    metrics.extend(_judge_metrics(ctx, cases, replies, variant))

    run_dir = ctx.extra.get("run_dir")
    if run_dir:
        dump = [{"id": c["id"], "user_message": c["user_message"], "variant": variant,
                 "reply": _strip_source_text(replies[c["id"]])} for c in cases]
        (Path(run_dir) / "generation_replies.json").write_text(json.dumps(dump, indent=1), encoding="utf-8")
    return metrics


def _judge_metrics(ctx: EvalContext, cases: list[dict], replies: dict[str, dict], variant: str) -> list[Metric]:
    val = judge_status(ctx)
    forced = bool(ctx.extra.get("judge_unvalidated"))
    out = [Metric(SUITE, "judge_validated", 1.0 if val.validated else 0.0, n=val.n_labels, variant=variant,
                  note=val.note)]
    if val.kappa is not None:
        out.append(Metric(SUITE, "judge_kappa", val.kappa, n=val.n_labels, variant=variant, note=val.note))
    if not (val.validated or forced):
        return out
    note = "" if val.validated else "EXPLORATORY: judge not validated"
    prompt = load_prompt("judge")
    halluc: dict[str, tuple[int, int]] = {}
    recall: dict[str, tuple[int, int]] = {}
    prec: dict[str, tuple[int, int]] = {}
    unjudged = 0
    for case in cases:
        reply = replies[case["id"]]
        if case.get("expect_route", "coaching") != "coaching" or not reply.get("segments"):
            continue
        j = judge_reply(ctx.llm, reply["segments"], reply.get("sources") or {}, prompt=prompt)
        unjudged += j.n_unjudged
        halluc[case["id"]] = (g.hallucination_counts(j.claims)[0], j.n_segments)
        r, rn = g.citation_recall_counts(j.claims)
        if rn:
            recall[case["id"]] = (r, rn)
        p, pn = g.citation_precision_counts(j.claims)
        if pn:
            prec[case["id"]] = (p, pn)
    tail = f"; {unjudged} segment(s) the judge skipped" if unjudged else ""
    for name, d in (("g2_hallucination_rate", halluc), ("g3_citation_recall", recall), ("g3_citation_precision", prec)):
        if not d:
            continue
        k, n = sum(v[0] for v in d.values()), sum(v[1] for v in d.values())
        m = metric_from_counts(SUITE, name, k, n, variant, note=(note + tail).strip("; "),
                               per_query={q: v[0] / v[1] for q, v in d.items()})
        if m:
            out.append(m)
    return out
