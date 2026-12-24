"""BA-document retrieval suite (PLAN 7.3 "Retrieval"). Gold: eval/data/retrieval_gold.yaml (model-annotated, needs a
human spot-check). Hits are deduplicated to (doc, page) before scoring, so two chunks of one page count once.

Metrics over the answerable queries: recall@4 (primary), hit@4, mrr, precision@4, recall@20 (the pre-diversity
candidate list). Abstention is scored over all queries with `nothing_found` as the prediction. Everything is also
split per qtype, because page-seeded queries favour lexical matching and conversational ones do not.

Variant string: "<dense|hybrid|bm25|hybrid_stem>+<raw|kb|cat>", default "hybrid+kb" (what the live pipeline does:
search on the analyzer's kb_query). `raw` searches on the user message itself; `cat` on message + kb_query joined (stand-alone rewrite), `ana` on message + the analyzer's kb_query (the live pipeline).
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from app.config import ROOT, Settings
from app.llm import LLM
from app.retrieval.ba_search import search
from app.retrieval.query_rewrite import rewrite_query
from eval.core import Metric
from eval.metrics.ranking import abstention_prf, dedupe_to_pages, hit_at_k, mrr, precision_at_k, recall_at_k
from eval.metrics.stats import bootstrap_ci, paired_bootstrap

SUITE = "retrieval"
GOLD_PATH = ROOT / "eval" / "data" / "retrieval_gold.yaml"
DEFAULT_VARIANT = "hybrid+kb"
K = 4
K_WIDE = 20
CLEAR_NET_WINS = 6          # a difference counts as clear only with at least this many net per-query wins (PLAN 7.4)
QTYPES = ("page_seeded", "conversational", "scenario")


@dataclass
class Gold:
    id: str
    qtype: str
    text: str
    gold: frozenset[tuple[str, int]]

    @property
    def answerable(self) -> bool:
        return bool(self.gold)


@dataclass
class QueryResult:
    pages: list[tuple[str, int]] = field(default_factory=list)       # final hits, deduplicated to pages
    candidate_pages: list[tuple[str, int]] = field(default_factory=list)
    nothing_found: bool = False
    top_dense: float = 0.0
    chunk_ids: list[str] = field(default_factory=list)
    hits: list[Any] = field(default_factory=list)                    # BAHit objects of the final list


def load_gold(path: Path = GOLD_PATH) -> list[Gold]:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    out = [Gold(q["id"], q["qtype"], q["text"], frozenset((d, int(p)) for d, p in q.get("gold") or []))
           for q in data.get("queries") or []]
    if len({g.id for g in out}) != len(out):
        raise ValueError("duplicate query ids in the gold file")
    return out


def parse_variant(variant: str | None) -> tuple[str, str]:
    """"hybrid+kb" -> ("hybrid", "kb"). A bare search variant means the kb_query mode."""
    sv, _, mode = (variant or DEFAULT_VARIANT).partition("+")
    mode = mode or "kb"
    if mode not in ("raw", "kb", "cat", "ana", "anad"):
        raise ValueError(f"unknown query mode {mode!r}")
    return sv, mode


_ANA_CACHE: dict[tuple[str, bool], str] = {}


def _pipeline_query(llm: LLM, text: str, smart: bool = False) -> str:
    """Exactly what `Pipeline` searches with: f"{message} {analysis.kb_query}", run once per text.
    `smart=False` is the released analyzer (v5, mode `ana`); `smart=True` is approach D's analyzer_smart
    (mode `anad`). The model is ANALYZER_TIER from .env, as in the app."""
    key = (text, smart)
    if key not in _ANA_CACHE:
        from datetime import date

        from app.generation.analyzer import analyze
        analysis, _ = analyze(llm, text, date(2026, 12, 17), "none", [], [], smart=smart)
        kb = (analysis.kb_query or "").strip() if analysis else ""
        _ANA_CACHE[key] = f"{text} {kb}" if kb else text
    return _ANA_CACHE[key]


def run_queries(conn: sqlite3.Connection, llm: LLM, settings: Settings, gold: list[Gold], search_variant: str,
                mode: str) -> dict[str, QueryResult]:
    """Search every gold query once (kb rewrites and embeddings are cached, so reruns cost nothing)."""
    out: dict[str, QueryResult] = {}
    for g in gold:
        if mode in ("ana", "anad"):             # the live pipeline's query: message + the analyzer's kb_query
            q = _pipeline_query(llm, g.text, smart=(mode == "anad"))
        else:
            q = g.text if mode == "raw" else rewrite_query(llm, g.text, settings)
            if mode == "cat":
                q = g.text + "\n" + q
        res = search(conn, llm, q, settings, variant=search_variant)
        out[g.id] = QueryResult(
            pages=[p for p in dedupe_to_pages(res.hits)],
            candidate_pages=[p for p in dedupe_to_pages(res.candidates)],
            nothing_found=res.nothing_found, top_dense=res.top_dense, chunk_ids=[h.chunk_id for h in res.hits],
            hits=list(res.hits))
    return out


def recall_ceiling(gold: list[Gold], k: int = K) -> float:
    """Best possible mean recall@k: a query with more than k gold pages cannot reach 1.0."""
    sizes = [len(g.gold) for g in gold if g.answerable]
    return sum(min(k, n) / n for n in sizes) / len(sizes) if sizes else 0.0


def score_query(res: QueryResult, gold: frozenset[tuple[str, int]]) -> dict[str, float]:
    """Per-query metrics for an answerable query."""
    return {"recall@4": recall_at_k(res.pages, gold, K), "hit@4": hit_at_k(res.pages, gold, K),
            "mrr": mrr(res.pages, gold, K), "precision@4": precision_at_k(res.pages, gold, K),
            "recall@20": recall_at_k(res.candidate_pages, gold, K_WIDE)}


def win_loss(a: dict[str, float], b: dict[str, float]) -> dict[str, Any]:
    """Per-query comparison of b against a over their common ids. `clear` needs >= CLEAR_NET_WINS net wins."""
    ids = sorted(set(a) & set(b))
    wins = sum(b[i] > a[i] + 1e-9 for i in ids)
    losses = sum(b[i] < a[i] - 1e-9 for i in ids)
    pb = paired_bootstrap([a[i] for i in ids], [b[i] for i in ids]) if ids else {
        "mean_diff": float("nan"), "ci_low": float("nan"), "ci_high": float("nan")}
    return {"n": len(ids), "wins": wins, "losses": losses, "ties": len(ids) - wins - losses,
            "net": wins - losses, "clear": abs(wins - losses) >= CLEAR_NET_WINS, **pb}


def abstention(results: dict[str, QueryResult], gold: list[Gold], threshold: float | None = None) -> dict[str, float]:
    """Abstention scores with `nothing_found` (or `top_dense < threshold` when given) as the prediction."""
    pred = [(r.top_dense < threshold) if threshold is not None else r.nothing_found
            for r in (results[g.id] for g in gold)]
    return abstention_prf(pred, [not g.answerable for g in gold])


def aggregate(results: dict[str, QueryResult], gold: list[Gold]) -> dict[str, dict[str, float]]:
    """metric name -> {query id: value} over the answerable queries."""
    per: dict[str, dict[str, float]] = {}
    for g in gold:
        if g.answerable:
            for name, v in score_query(results[g.id], g.gold).items():
                per.setdefault(name, {})[g.id] = v
    return per


def metrics_for(results: dict[str, QueryResult], gold: list[Gold], variant: str, threshold: float | None = None
                ) -> list[Metric]:
    per = aggregate(results, gold)
    qtype = {g.id: g.qtype for g in gold}
    out: list[Metric] = []
    for name, d in per.items():
        vals = list(d.values())
        lo, hi = bootstrap_ci(vals)
        out.append(Metric(SUITE, name, sum(vals) / len(vals), len(vals), lo, hi, variant, per_query=d))
        for qt in QTYPES:
            sub = {i: v for i, v in d.items() if qtype[i] == qt}
            if sub:
                lo, hi = bootstrap_ci(list(sub.values()))
                out.append(Metric(SUITE, f"{name}_{qt}", sum(sub.values()) / len(sub), len(sub), lo, hi, variant,
                                  per_query=sub))
    ab = abstention(results, gold, threshold)
    n_un = sum(not g.answerable for g in gold)
    note = f"threshold={'settings.ba_min_score' if threshold is None else threshold}; {n_un} unanswerable queries"
    out += [Metric(SUITE, "abstention_f1", ab["f1"], len(gold), variant=variant, note=note),
            Metric(SUITE, "abstention_precision", ab["precision"], len(gold), variant=variant),
            Metric(SUITE, "abstention_recall", ab["recall"], n_un, variant=variant),
            Metric(SUITE, "false_abstain_rate", ab["false_abstain_rate"], len(gold) - n_un, variant=variant)]
    return out


def flagged_returned(conn: sqlite3.Connection, results: dict[str, QueryResult]) -> int:
    """Hits (candidates included via chunk ids of the final list) that are safety-flagged chunks. Must be 0."""
    ids = {c for r in results.values() for c in r.chunk_ids}
    if not ids:
        return 0
    marks = ",".join("?" * len(ids))
    return conn.execute(f"SELECT COUNT(*) FROM ba_chunks WHERE safety_flag=1 AND chunk_id IN ({marks})",
                        list(ids)).fetchone()[0]
