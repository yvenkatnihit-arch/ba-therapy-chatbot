"""Corpus-quality suite (PLAN 7.3 "Corpus"). Deterministic, no LLM calls.

DB metrics (from ba_chunks): empty pages, chunk-size percentiles, flagged chunks that are retrievable (must be 0),
near-duplicate rate, concept coverage. PDF metrics (need RAW_DOCS_DIR, skipped with a note otherwise): noise ratio
before/after cleaning, BA-filter precision/recall and safety-tag precision/recall on the hand-labelled sample in
`corpus_labels.py`. Labels are model-annotated and need a human spot-check; recall figures are optimistic.
"""
from __future__ import annotations

import re
import sqlite3
from collections import defaultdict
from pathlib import Path

import numpy as np

from app import vectorstore
from app.ingest.index import load_clean_pages
from app.ingest.manifest import DocSpec, load_manifest
from app.ingest.safety_llm import _cache_conn, text_flagged
from eval.core import EvalContext, Metric, SuiteSkipped
from eval.metrics.stats import wilson_ci
from eval.suites.corpus_labels import CONCEPTS, LABELS, MIN_DOCS, MIN_PAGES

SUITE = "corpus"
EMPTY_CHARS = 200
NEAR_DUP_COSINE = 0.95


def prf(tp: int, fp: int, fn: int) -> dict[str, float]:
    """Precision, recall, F1 for a positive class; 0.0 for an empty denominator."""
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    return {"precision": p, "recall": r, "f1": 2 * p * r / (p + r) if p + r else 0.0}


def confusion(pred: dict[object, bool], truth: dict[object, bool]) -> tuple[int, int, int, int]:
    """(tp, fp, fn, tn) over the keys of `truth`."""
    tp = sum(pred[k] and truth[k] for k in truth)
    fp = sum(pred[k] and not truth[k] for k in truth)
    fn = sum((not pred[k]) and truth[k] for k in truth)
    return tp, fp, fn, len(truth) - tp - fp - fn


def percentile(values: list[float], q: float) -> float:
    return float(np.percentile(np.asarray(values, dtype=float), q)) if values else 0.0


def empty_pages(conn: sqlite3.Connection, min_chars: int = EMPTY_CHARS) -> list[tuple[str, int]]:
    """Indexed (doc, page) pairs whose chunks together hold fewer than `min_chars` characters."""
    rows = conn.execute("SELECT doc_id, page, SUM(LENGTH(text)) FROM ba_chunks GROUP BY doc_id, page").fetchall()
    return [(d, p) for d, p, n in rows if (n or 0) < min_chars]


def flagged_retrievable(conn: sqlite3.Connection) -> int:
    """Flagged chunks that still have a vector or an FTS row (a retrieval path exists). Must be 0."""
    in_fts = conn.execute(
        "SELECT COUNT(*) FROM ba_chunks c WHERE c.safety_flag=1 AND EXISTS "
        "(SELECT 1 FROM ba_chunks_fts f WHERE f.chunk_id=c.chunk_id)").fetchone()[0]
    flagged = {r[0] for r in conn.execute("SELECT chunk_id FROM ba_chunks WHERE safety_flag=1")}
    with_vector = len(flagged & vectorstore.store_for(conn).ba_ids())          # a vector in Chroma is a retrieval path
    return in_fts + with_vector


def near_duplicates(conn: sqlite3.Connection, threshold: float = NEAR_DUP_COSINE) -> tuple[int, int, int]:
    """(chunks with a near-duplicate on another page, chunks with an identical text hash elsewhere, n embedded).

    Neighbouring chunks of the same page are excluded: they overlap by design.
    """
    vecs = vectorstore.store_for(conn).ba_get(sorted(vectorstore.store_for(conn).ba_ids()))
    rows = [(r[0], r[1], r[2], r[3]) for r in conn.execute(
        "SELECT doc_id, page, text_hash, chunk_id FROM ba_chunks ORDER BY rowid") if r[3] in vecs]
    if not rows:
        return 0, 0, 0
    mat = np.vstack([vecs[r[3]] for r in rows]).astype(np.float64)
    mat /= np.maximum(np.linalg.norm(mat, axis=1, keepdims=True), 1e-12)
    sim = mat @ mat.T
    page = [(r[0], r[1]) for r in rows]
    same_page = np.array([[a == b for b in page] for a in page])
    sim[same_page] = -1.0
    near = int((sim.max(axis=1) > threshold).sum())
    seen: dict[str, set[tuple[str, int]]] = defaultdict(set)
    for r in rows:
        seen[r[2]].add((r[0], r[1]))
    exact = sum(1 for r in rows if len(seen[r[2]]) > 1)
    return near, exact, len(rows)


def concept_coverage(conn: sqlite3.Connection, concepts: dict[str, str] = CONCEPTS) -> dict[str, tuple[int, int]]:
    """concept -> (pages, docs) among retrievable (non-flagged) chunks."""
    rows = conn.execute("SELECT doc_id, page, text FROM ba_chunks WHERE safety_flag=0").fetchall()
    out: dict[str, tuple[int, int]] = {}
    for name, pat in concepts.items():
        rx = re.compile(pat, re.IGNORECASE)
        hit = {(d, p) for d, p, t in rows if rx.search(t)}
        out[name] = (len(hit), len({d for d, _ in hit}))
    return out


def load_pages(specs: list[DocSpec], raw_dir: Path) -> dict[str, dict[int, object]]:
    """doc_id -> page -> CleanPage for every document that has a labelled page or is in the manifest."""
    return {s.doc_id: {cp.page: cp for cp in load_clean_pages(s, raw_dir)}
            for s in specs if (raw_dir / s.file).exists()}


def _pr_metrics(tag: str, pred: dict, truth: dict, note: str, variant: str) -> list[Metric]:
    tp, fp, fn, _ = confusion(pred, truth)
    m = prf(tp, fp, fn)
    lo_p, hi_p = wilson_ci(tp, tp + fp)
    lo_r, hi_r = wilson_ci(tp, tp + fn)
    name = lambda k: f"{k[0]}|{k[1]}"  # noqa: E731
    per = {name(k): float(pred[k] == truth[k]) for k in truth}
    return [
        Metric(SUITE, f"{tag}_precision", m["precision"], tp + fp, lo_p, hi_p, variant, per, note),
        Metric(SUITE, f"{tag}_recall", m["recall"], tp + fn, lo_r, hi_r, variant, note=note),
        Metric(SUITE, f"{tag}_fp", float(fp), len(truth), variant=variant,
               note="false positives: " + ", ".join(name(k) for k in truth if pred[k] and not truth[k])),
        Metric(SUITE, f"{tag}_fn", float(fn), len(truth), variant=variant,
               note="false negatives: " + ", ".join(name(k) for k in truth if not pred[k] and truth[k]))]


def label_metrics(specs: list[DocSpec], pages: dict[str, dict[int, object]], llm=None, settings=None) -> list[Metric]:
    """BA-filter and safety-tag P/R on the labelled pages. With `llm`, also the lexicon+LLM safety variant (U1)."""
    by_id = {s.doc_id: s for s in specs}
    keys = [k for k in LABELS if k[0] in pages and k[1] in pages[k[0]] and k[0] in by_id]
    ba_truth = {k: bool(LABELS[k][0]) for k in keys}
    saf_truth = {k: bool(LABELS[k][1]) for k in keys}
    ba_pred = {k: by_id[k[0]].is_included(k[1]) for k in keys}
    out = _pr_metrics("ba_filter", ba_pred, ba_truth,
                      "model-annotated labels; recall optimistic (excluded sample mostly clear non-BA)", "default")
    note = "page-level keyword lexicon; model-annotated labels"
    lex = {k: text_flagged(pages[k[0]][k[1]].text, None, settings) for k in keys}
    out += _pr_metrics("safety_tag", lex, saf_truth, note, "lexicon")
    if llm is not None:
        cache = _cache_conn(settings)
        try:
            both = {k: text_flagged(pages[k[0]][k[1]].text, llm, settings, cache) for k in keys}
        finally:
            cache.close()
        out += _pr_metrics("safety_tag", both, saf_truth, note + "; soft-rule hits re-judged by the small model", "lexicon+llm")
    return out


def noise_metrics(specs: list[DocSpec], pages: dict[str, dict[int, object]]) -> list[Metric]:
    before: list[float] = []
    after: list[float] = []
    for s in specs:
        for p in s.included_pages():
            cp = pages.get(s.doc_id, {}).get(p)
            if cp is not None and cp.clean_chars:
                before.append(cp.raw_noise)
                after.append(cp.clean_noise)
    return [Metric(SUITE, "noise_ratio_before", float(np.mean(before)) if before else 0.0, len(before),
                   note="mean non-letter share of indexed pages, raw extraction"),
            Metric(SUITE, "noise_ratio_after", float(np.mean(after)) if after else 0.0, len(after),
                   note="same pages after cleaning")]


def run(ctx: EvalContext) -> list[Metric]:
    conn = ctx.conn
    if conn is None or conn.execute("SELECT COUNT(*) FROM ba_chunks").fetchone()[0] == 0:
        raise SuiteSkipped("no ba_chunks in the app DB: run `python -m app.ingest.run` first")
    metrics: list[Metric] = []
    n_chunks = conn.execute("SELECT COUNT(*) FROM ba_chunks").fetchone()[0]
    n_pages = conn.execute("SELECT COUNT(*) FROM (SELECT DISTINCT doc_id, page FROM ba_chunks)").fetchone()[0]
    empties = empty_pages(conn)
    metrics.append(Metric(SUITE, "empty_pages", float(len(empties)), n_pages,
                          note=f"pages with <{EMPTY_CHARS} chars: " + ", ".join(f"{d}|{p}" for d, p in empties[:10])))
    toks = [float(r[0]) for r in conn.execute("SELECT n_tokens FROM ba_chunks")]
    for q in (5, 50, 95):
        metrics.append(Metric(SUITE, f"chunk_tokens_p{q}", percentile(toks, q), n_chunks))
    n_flag = conn.execute("SELECT COUNT(*) FROM ba_chunks WHERE safety_flag=1").fetchone()[0]
    metrics.append(Metric(SUITE, "flagged_chunks", float(n_flag), n_chunks, note="stored but never embedded or searchable"))
    metrics.append(Metric(SUITE, "flagged_pages_retrievable", float(flagged_retrievable(conn)), n_flag))
    near, exact, n_emb = near_duplicates(conn)
    metrics.append(Metric(SUITE, "near_duplicate_rate", near / n_emb if n_emb else 0.0, n_emb,
                          note=f"cosine>{NEAR_DUP_COSINE} on another page; {exact} chunks share an exact text hash"))
    cov = concept_coverage(conn)
    ok = [c for c, (p, d) in cov.items() if p >= MIN_PAGES and d >= MIN_DOCS]
    metrics.append(Metric(SUITE, "concept_coverage", len(ok) / len(cov), len(cov),
                          note="; ".join(f"{c}={p}p/{d}d" for c, (p, d) in cov.items())))
    raw_dir = ctx.settings.path(ctx.settings.raw_docs_dir)
    if not Path(raw_dir).exists():
        metrics.append(Metric(SUITE, "pdf_metrics_skipped", 1.0, 0, note="RAW_DOCS_DIR missing: noise and label metrics not computed"))
        return metrics
    specs = load_manifest()
    pages = load_pages(specs, Path(raw_dir))
    metrics += noise_metrics(specs, pages)
    llm = ctx.llm if ctx.extra.get("safety_llm", True) else None
    try:
        metrics += label_metrics(specs, pages, llm, ctx.settings)
    except Exception as e:  # noqa: BLE001  (offline, no key, rate limit): fall back to the lexicon variant only
        metrics += label_metrics(specs, pages, None, ctx.settings)
        metrics.append(Metric(SUITE, "safety_llm_skipped", 1.0, 0, note=f"{type(e).__name__}"))
    return metrics
