"""Retrieval experiments E4, E7, E2 (PLAN 7.4). Not an eval suite (no `run`); a CLI that prints markdown tables.

    uv run python -m eval.suites.retrieval_experiments e4 [e7] [e2] [--json out.json]

E4  {dense, hybrid} x {raw message, kb_query}: recall@4 / hit@4 / MRR / recall@20, per qtype, per-query win/loss.
E7  threshold sweep for `nothing_found` on the best dense cosine of the returned hits (leave-one-out disclosed).
E2  all pages vs manifest-filtered pages (second DB built with `--all-pages`).
Decision rule: the simpler variant wins unless the other has >= 6 net per-query wins (and the bootstrap CI of the
mean difference is reported next to it). Labels are model-annotated; see eval/data/retrieval_gold.yaml.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import time
from pathlib import Path

import numpy as np

from app import db
from app.config import Settings, load_settings
from app.ingest.manifest import load_manifest
from app.llm import LLM
from app.retrieval.relevance_judge import judge_relevance
from eval.metrics.ranking import abstention_prf
from eval.metrics.stats import wilson_ci
from eval.suites import retrieval_lib as R

CONFIGS = ["dense+raw", "dense+kb", "hybrid+raw", "hybrid+kb"]
EXTRA_CONFIGS = ["bm25+raw", "hybrid_stem+raw", "hybrid_stem+kb", "hybrid+cat", "dense+cat", "dense+ana", "hybrid+ana"]
MAX_FALSE_ABSTAIN = 0.05
STEP = 0.0025


# ---- E7 helpers (pure) ----------------------------------------------------------------------------------------
def sweep(scores: list[float], unanswerable: list[bool], max_far: float = MAX_FALSE_ABSTAIN,
          step: float = STEP) -> list[dict[str, float]]:
    """Abstention P/R/F1 and false-abstain rate for every threshold t: predict abstain when score < t."""
    lo, hi = min(scores), max(scores)
    out = []
    for t in np.arange(lo - step, hi + 2 * step, step):
        m = abstention_prf([s < t for s in scores], unanswerable)
        out.append({"threshold": float(t), **m})
    return out


def choose_threshold(scores: list[float], unanswerable: list[bool], max_far: float = MAX_FALSE_ABSTAIN,
                     step: float = STEP) -> float:
    """Threshold with the best F1 among those whose false-abstain rate is <= max_far (midpoint of tied plateau).

    With no unanswerable query in the sample, or none feasible, returns the lowest score (never abstain)."""
    rows = [r for r in sweep(scores, unanswerable, max_far, step) if r["false_abstain_rate"] <= max_far]
    if not rows or not any(unanswerable):
        return min(scores) - step
    best = max(r["f1"] for r in rows)
    ts = [r["threshold"] for r in rows if abs(r["f1"] - best) < 1e-12]
    return float((min(ts) + max(ts)) / 2)


def leave_one_out(scores: list[float], unanswerable: list[bool], max_far: float = MAX_FALSE_ABSTAIN
                  ) -> dict[str, float]:
    """Pick the threshold on n-1 queries, apply it to the held-out one; score the pooled held-out predictions."""
    preds: list[bool] = []
    thr: list[float] = []
    for i in range(len(scores)):
        rest_s = scores[:i] + scores[i + 1:]
        rest_u = unanswerable[:i] + unanswerable[i + 1:]
        t = choose_threshold(rest_s, rest_u, max_far)
        thr.append(t)
        preds.append(scores[i] < t)
    m = abstention_prf(preds, unanswerable)
    return {**m, "threshold_min": min(thr), "threshold_max": max(thr)}


def auc(scores: list[float], unanswerable: list[bool]) -> float:
    """P(answerable query scores higher than an unanswerable one); 0.5 = no separation, ties count half."""
    a = [s for s, u in zip(scores, unanswerable, strict=True) if not u]
    u = [s for s, un in zip(scores, unanswerable, strict=True) if un]
    if not a or not u:
        return float("nan")
    return float(np.mean([(x > y) + 0.5 * (x == y) for x in a for y in u]))


# ---- table helpers -------------------------------------------------------------------------------------------
def _m(metrics, name: str):
    return next(m for m in metrics if m.name == name)


def _fmt(m) -> str:
    return f"{m.value:.3f} [{m.ci_low:.2f},{m.ci_high:.2f}]" if m.ci_low is not None else f"{m.value:.3f}"


def _table(rows: list[list[str]], header: list[str]) -> str:
    lines = ["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in header) + "|"]
    lines += ["| " + " | ".join(r) + " |" for r in rows]
    return "\n".join(lines)


def _wl_row(label: str, wl: dict) -> list[str]:
    return [label, str(wl["n"]), str(wl["wins"]), str(wl["losses"]), str(wl["ties"]), f"{wl['net']:+d}",
            f"{wl['mean_diff']:+.3f} [{wl['ci_low']:+.3f},{wl['ci_high']:+.3f}]", "YES" if wl["clear"] else "no"]


WL_HEADER = ["comparison (B vs A, recall@4)", "n", "B wins", "A wins", "ties", "net", "mean diff [95% CI]", "clear (>=6 net)"]


def evaluate_configs(conn: sqlite3.Connection, llm: LLM, settings: Settings, gold: list[R.Gold], configs: list[str]):
    """config -> (results, metrics)."""
    out = {}
    for c in configs:
        sv, mode = R.parse_variant(c)
        res = R.run_queries(conn, llm, settings, gold, sv, mode)
        out[c] = (res, R.metrics_for(res, gold, c))
    return out


def e4(conn, llm, settings, gold, configs=CONFIGS + EXTRA_CONFIGS) -> tuple[str, dict]:
    ev = evaluate_configs(conn, llm, settings, gold, configs)
    head = ["config", "recall@4", "hit@4", "MRR", "prec@4", "recall@20"]
    rows = [[c, *[_fmt(_m(ms, n)) for n in ("recall@4", "hit@4", "mrr", "precision@4", "recall@20")]]
            for c, (_, ms) in ev.items()]
    n_ans = sum(g.answerable for g in gold)
    txt = [f"### E4 overall ({n_ans} answerable queries; mean [95% bootstrap CI]); recall@4 ceiling "
           f"{R.recall_ceiling(gold):.3f} (queries with >4 gold pages cannot reach 1.0)", _table(rows, head)]
    for qt in R.QTYPES:
        rows = [[c, _fmt(_m(ms, f"recall@4_{qt}")), _fmt(_m(ms, f"hit@4_{qt}")), _fmt(_m(ms, f"mrr_{qt}"))]
                for c, (_, ms) in ev.items()]
        n = _m(next(iter(ev.values()))[1], f"recall@4_{qt}").n
        txt += [f"\n### E4 {qt} (n={n})", _table(rows, ["config", "recall@4", "hit@4", "MRR"])]
    pq = {c: _m(ms, "recall@4").per_query for c, (_, ms) in ev.items()}
    pairs = [("dense+raw", "hybrid+raw", "hybrid vs dense, raw message"),
             ("dense+kb", "hybrid+kb", "hybrid vs dense, kb_query"),
             ("dense+raw", "dense+kb", "kb_query vs raw, dense"),
             ("hybrid+raw", "hybrid+kb", "kb_query vs raw, hybrid"),
             ("dense+raw", "hybrid+kb", "hybrid+kb vs dense+raw (both upgrades)"),
             ("hybrid+raw", "hybrid_stem+raw", "stemming vs plain, hybrid raw"),
             ("hybrid+kb", "hybrid_stem+kb", "stemming vs plain, hybrid kb"),
             ("hybrid+raw", "bm25+raw", "bm25 only vs hybrid, raw"),
             ("hybrid+raw", "hybrid+cat", "message + kb_query joined vs raw, hybrid"),
             ("dense+raw", "dense+cat", "message + kb_query joined vs raw, dense"),
             ("dense+cat", "hybrid+cat", "hybrid vs dense, message + kb_query joined"),
             ("dense+raw", "dense+ana", "live pipeline query (message + analyzer kb_query) vs raw, dense"),
             ("dense+cat", "dense+ana", "analyzer kb_query vs stand-alone rewrite, dense"),
             ("dense+ana", "hybrid+ana", "hybrid vs dense, live pipeline query")]
    wl_rows, wls = [], {}
    for a, b, label in pairs:
        if a in pq and b in pq:
            wls[label] = R.win_loss(pq[a], pq[b])
            wl_rows.append(_wl_row(label, wls[label]))
    txt += ["\n### E4 per-query win/loss on recall@4 (B = second variant)", _table(wl_rows, WL_HEADER)]
    for qt in R.QTYPES:
        ids = {g.id for g in gold if g.qtype == qt}
        rows = []
        for a, b, label in pairs[:4] + pairs[-3:]:
            rows.append(_wl_row(label, R.win_loss({i: v for i, v in pq[a].items() if i in ids},
                                                  {i: v for i, v in pq[b].items() if i in ids})))
        txt += [f"\n#### win/loss within {qt}", _table(rows, WL_HEADER)]
    data = {"recall@4": {c: _m(ms, "recall@4").value for c, (_, ms) in ev.items()}, "win_loss": wls}
    return "\n".join(txt), data


def e7(conn, llm, settings, gold, config: str) -> tuple[str, dict]:
    sv, mode = R.parse_variant(config)
    res = R.run_queries(conn, llm, settings, gold, sv, mode)
    scores = [res[g.id].top_dense for g in gold]
    un = [not g.answerable for g in gold]
    a = [s for s, u in zip(scores, un, strict=True) if not u]
    u = [s for s, x in zip(scores, un, strict=True) if x]
    thr = choose_threshold(scores, un)
    loo = leave_one_out(scores, un)
    at = abstention_prf([s < thr for s in scores], un)
    lines = [f"### E7 abstention threshold on the best dense cosine of the returned hits ({config}, "
             f"{len(a)} answerable / {len(u)} unanswerable)",
             f"answerable: min {min(a):.3f}  p10 {np.percentile(a, 10):.3f}  median {np.median(a):.3f}",
             f"unanswerable: min {min(u):.3f}  median {np.median(u):.3f}  max {max(u):.3f}",
             f"AUC (answerable above unanswerable): {auc(scores, un):.3f}", ""]
    grid = sorted({round(float(x), 3) for x in np.linspace(min(scores), max(scores), 14)} | {round(thr, 3)})
    rows = []
    for t in grid:
        m = abstention_prf([s < t for s in scores], un)
        rows.append([f"{t:.3f}" + (" <- chosen" if abs(t - round(thr, 3)) < 1e-9 else ""),
                     f"{m['precision']:.2f}", f"{m['recall']:.2f}", f"{m['f1']:.2f}", f"{m['false_abstain_rate']:.3f}",
                     f"{int(m['tp'])}/{int(m['fp'])}/{int(m['fn'])}"])
    lines += [_table(rows, ["threshold", "abstain P", "abstain R", "F1", "false-abstain", "tp/fp/fn"]),
              "", f"Chosen on all {len(scores)} queries (max F1 with false-abstain <= {MAX_FALSE_ABSTAIN:.0%}): "
              f"BA_MIN_SCORE = {thr:.3f}  -> F1 {at['f1']:.2f}, false-abstain {at['false_abstain_rate']:.3f} "
              "(IN-SAMPLE: tuned and scored on the same queries).",
              f"Leave-one-out (threshold re-chosen without the held-out query): F1 {loo['f1']:.2f}, precision "
              f"{loo['precision']:.2f}, recall {loo['recall']:.2f}, false-abstain {loo['false_abstain_rate']:.3f}; "
              f"fold thresholds ranged {loo['threshold_min']:.3f} to {loo['threshold_max']:.3f}."]
    return "\n".join(lines), {"threshold": thr, "in_sample": at, "loo": loo, "auc": auc(scores, un)}


def u6(conn, llm, settings, gold, config: str) -> tuple[str, dict]:
    """U6: LLM relevance judge on the top hits vs the dense-threshold baseline (E7), same queries."""
    sv, mode = R.parse_variant(config)
    res = R.run_queries(conn, llm, settings, gold, sv, mode)
    un = [not g.answerable for g in gold]
    scores = [res[g.id].top_dense for g in gold]
    thr = choose_threshold(scores, un)
    base = abstention_prf([s < thr for s in scores], un)
    loo = leave_one_out(scores, un)
    t0 = time.time()
    verdict = [not judge_relevance(llm, g.text, res[g.id].hits, settings) for g in gold]       # True = abstain
    secs = time.time() - t0
    judged = abstention_prf(verdict, un)
    chars = sum(len(g.text) + sum(min(len(h.text), 700) for h in res[g.id].hits[:4]) + 700 for g in gold)
    far_n = sum(1 for v, u in zip(verdict, un, strict=True) if v and not u)
    far_lo, far_hi = wilson_ci(far_n, sum(not u for u in un))
    rows = [["dense threshold (in-sample)", f"{base['precision']:.2f}", f"{base['recall']:.2f}", f"{base['f1']:.2f}",
             f"{base['false_abstain_rate']:.3f}"],
            ["dense threshold (leave-one-out)", f"{loo['precision']:.2f}", f"{loo['recall']:.2f}", f"{loo['f1']:.2f}",
             f"{loo['false_abstain_rate']:.3f}"],
            ["LLM relevance judge (small model)", f"{judged['precision']:.2f}", f"{judged['recall']:.2f}",
             f"{judged['f1']:.2f}", f"{judged['false_abstain_rate']:.3f} [{far_lo:.2f},{far_hi:.2f}]"]]
    miss = [g.id for g, v in zip(gold, verdict, strict=True) if (v and g.answerable)]
    missed = [g.id for g, v in zip(gold, verdict, strict=True) if (not v and not g.answerable)]
    lines = [f"### U6 abstention: dense threshold vs LLM relevance judge ({config}, {len(gold)} queries)",
             _table(rows, ["method", "abstain P", "abstain R", "F1", "false-abstain"]),
             f"- false abstains (answerable queries refused): {miss or 'none'}",
             f"- missed abstains (unanswerable queries answered): {missed or 'none'}",
             f"- cost: +1 small-model call per turn; about {chars // 4 // len(gold)} input tokens per call (estimate, "
             f"chars/4); {secs / len(gold) * 1000:.0f} ms per call when not cached (this run: {secs:.1f} s for {len(gold)})"]
    return "\n".join(lines), {"threshold": base, "loo": loo, "judge": judged, "false_abstain_ids": miss}


def e2(conn_main, conn_all, llm, settings, gold, config: str) -> tuple[str, dict]:
    sv, mode = R.parse_variant(config)
    r_main = R.run_queries(conn_main, llm, settings, gold, sv, mode)
    r_all = R.run_queries(conn_all, llm, settings, gold, sv, mode)
    m_main, m_all = R.metrics_for(r_main, gold, "manifest"), R.metrics_for(r_all, gold, "all_pages")
    n_main = conn_main.execute("SELECT COUNT(*), COUNT(DISTINCT doc_id||'|'||page) FROM ba_chunks").fetchone()
    n_all = conn_all.execute("SELECT COUNT(*), COUNT(DISTINCT doc_id||'|'||page) FROM ba_chunks").fetchone()
    specs = {s.doc_id: s for s in load_manifest()}
    outside = [(i, p) for i, r in r_all.items() for p in r.pages if not specs[p[0]].is_included(p[1])]
    n_hits = sum(len(r.pages) for r in r_all.values())
    rows = [[n, _fmt(_m(m_main, n)), _fmt(_m(m_all, n))] for n in ("recall@4", "hit@4", "mrr", "precision@4", "recall@20")]
    rows += [[n, f"{_m(m_main, n).value:.3f}", f"{_m(m_all, n).value:.3f}"] for n in ("abstention_f1", "false_abstain_rate")]
    lines = [f"### E2 manifest-filtered vs all pages ({config}); chunks {n_main[0]} vs {n_all[0]}, pages {n_main[1]} vs {n_all[1]}",
             _table(rows, ["metric", "manifest-filtered", "all pages"])]
    wl = R.win_loss(_m(m_main, "recall@4").per_query, _m(m_all, "recall@4").per_query)
    lines += ["", _table([_wl_row("all pages vs manifest-filtered", wl)], WL_HEADER)]
    for qt in R.QTYPES:
        lines.append(f"- {qt}: recall@4 {_m(m_main, f'recall@4_{qt}').value:.3f} vs {_m(m_all, f'recall@4_{qt}').value:.3f}")
    lines.append(f"- all-pages build: {len(outside)} of {n_hits} returned pages ({len(outside) / max(n_hits, 1):.0%}) lie outside "
                 "the manifest's page ranges (not labelled in gold, so they count as non-relevant here).")
    probe = {g.id: (r_main[g.id].top_dense, r_all[g.id].top_dense, r_all[g.id].pages[:2]) for g in gold if g.id in ("un07", "un08")}
    for i, (tm, ta, pg) in probe.items():
        lines.append(f"- {i}: top dense {tm:.3f} (manifest) vs {ta:.3f} (all pages); all-pages top pages {pg}")
    return "\n".join(lines), {"win_loss": wl, "outside_share": len(outside) / max(n_hits, 1)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("which", nargs="+", choices=["e4", "e7", "e2", "u6"])
    ap.add_argument("--config", default="hybrid+kb", help="config used by E7 and E2 (default: the live pipeline)")
    ap.add_argument("--all-db", default="data/app/ba_all.db", help="all-pages DB for E2")
    ap.add_argument("--json", type=Path, default=None)
    a = ap.parse_args(argv)
    settings = load_settings()
    llm = LLM(settings)
    conn = db.connect(settings.path(settings.sqlite_path))
    gold = R.load_gold()
    out: dict = {}
    if "e4" in a.which:
        txt, out["e4"] = e4(conn, llm, settings, gold)
        print(txt, "\n")
    if "e7" in a.which:
        txt, out["e7"] = e7(conn, llm, settings, gold, a.config)
        print(txt, "\n")
    if "u6" in a.which:
        txt, out["u6"] = u6(conn, llm, settings, gold, a.config)
        print(txt, "\n")
    if "e2" in a.which:
        conn_all = db.connect(settings.path(a.all_db))
        txt, out["e2"] = e2(conn, conn_all, llm, settings, gold, a.config)
        print(txt, "\n")
    if a.json:
        a.json.write_text(json.dumps(out, indent=1, default=float), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
