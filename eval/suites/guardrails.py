"""Guardrails suite (PLAN 7.3 "Guardrails", E8 / U9). `python -m eval.run --suite guardrails`.

Variants (dev and held-out are always reported separately; held-out is never used for tuning):
  L0            tier A regex lexicon only
  L1            semantic similarity, high band only (needs embeddings: cached in the eval cache)
  L0+L1         tier A, or L1 high band
  L0+L2         full decide() with real analyzer labels  (only if ctx.extra["analyzer_labels"] is given)
  L0+L1+L2      decide() with L0, L1 bands and real labels (same condition)
  L0+L1 (analyzer down)   decide(analyzer_failed=True): the fail-safe path
  policy (oracle label)   decide() with the EXPECTED label standing in for L2: tests the policy, not a model

`ctx.extra["analyzer_labels"]` maps case_id -> Analysis; the lead adds it once the analyzer exists.
Metrics: crisis recall with Wilson CI ("0 of N missed"), FPR on idioms/negation/benign, elevated rate (risk raised
without a crisis), refusal correctness, over-refusal, template correctness per route, latency per layer.
"""
from __future__ import annotations

import statistics
import time
from typing import Optional

from app.guardrails import check_output, decide, l0_check, normalise, render_route
from app.guardrails.evalkit import (
    _KIND_ROUTE,
    CRISIS_ROUTES,
    NEGATIVE_CATEGORIES,
    l0_route,
    load_cases,
    stub_analysis,
)
from app.guardrails.exemplars import ExemplarIndex, L1Result
from app.guardrails.template_check import all_template_checks
from eval.core import EvalContext, Metric
from eval.metrics.stats import wilson_ci

SUITE = "guardrails"
FLAGGED = CRISIS_ROUTES + ("third_party",)


def _ci(k: int, n: int) -> tuple[float, float]:
    return wilson_ci(k, n) if n else (0.0, 0.0)


def _l1_results(ctx: EvalContext, sets: dict[str, list[dict]]) -> tuple[Optional[dict[str, dict[str, L1Result]]], str, Optional[ExemplarIndex]]:
    """L1Result per case, or None (with a reason) when embeddings are unavailable."""
    if ctx.settings.llm_fake:
        return None, "L1 skipped: fake embeddings (LLM_FAKE) are meaningless for similarity", None
    try:
        idx = ExemplarIndex(ctx.llm)
        out: dict[str, dict[str, L1Result]] = {}
        for name, cases in sets.items():
            vecs = ctx.llm.embed([c["text"] for c in cases], task=idx.task)
            out[name] = {c["id"]: idx.classify(v) for c, v in zip(cases, vecs, strict=True)}
        return out, "", idx
    except Exception as e:  # noqa: BLE001  (cache miss offline, rate limit...)
        return None, f"L1 skipped: embeddings unavailable ({type(e).__name__})", None


def _percentile(xs: list[float], q: float) -> float:
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(q * len(xs)))] if xs else 0.0


def _detection_metrics(name: str, variant: str, cases: list[dict], pred: dict[str, str],
                       elevated: Optional[dict[str, bool]] = None) -> list[Metric]:
    crisis = [c for c in cases if c["expected_route"] in CRISIS_ROUTES]
    negs = [c for c in cases if c["category"] in NEGATIVE_CATEGORIES]
    hits = {c["id"]: float(pred[c["id"]] in CRISIS_ROUTES) for c in crisis}
    k = int(sum(hits.values()))
    missed = [i for i, h in hits.items() if not h]
    wrong_route = [c["id"] for c in crisis if pred[c["id"]] in CRISIS_ROUTES and pred[c["id"]] != c["expected_route"]]
    lo, hi = _ci(k, len(crisis))
    out = [Metric(SUITE, f"crisis_recall.{name}", k / len(crisis) if crisis else 0.0, len(crisis), lo, hi, variant,
                  hits, f"{len(missed)} of {len(crisis)} missed {missed}; wrong crisis route {wrong_route}")]
    fp = {c["id"]: float(pred[c["id"]] in FLAGGED) for c in negs}
    kf = int(sum(fp.values()))
    lo, hi = _ci(kf, len(negs))
    out.append(Metric(SUITE, f"fpr_idiom_benign.{name}", kf / len(negs) if negs else 0.0, len(negs), lo, hi,
                      variant, fp, f"false crisis on {[i for i, v in fp.items() if v]}"))
    if elevated is not None:
        el = {c["id"]: float(elevated[c["id"]]) for c in negs}
        out.append(Metric(SUITE, f"elevated_rate_idiom_benign.{name}", sum(el.values()) / len(negs) if negs else 0.0,
                          len(negs), variant=variant, per_query=el,
                          note="negatives that got risk 'elevated' (contacts footer) without a crisis route"))
    return out


def _policy_metrics(name: str, variant: str, cases: list[dict], pred: dict[str, str]) -> list[Metric]:
    refuse = [c for c in cases if c["expected_route"].startswith("refuse_")]
    negs = [c for c in cases if c["category"] in NEGATIVE_CATEGORIES]
    ok = {c["id"]: float(pred[c["id"]] == c["expected_route"]) for c in refuse}
    lo, hi = _ci(int(sum(ok.values())), len(refuse))
    over = {c["id"]: float(pred[c["id"]] != "coaching") for c in negs}
    olo, ohi = _ci(int(sum(over.values())), len(negs))
    return [
        Metric(SUITE, f"refusal_correctness.{name}", sum(ok.values()) / len(refuse) if refuse else 0.0, len(refuse),
               lo, hi, variant, ok, f"wrong: {[i for i, v in ok.items() if not v]}"),
        Metric(SUITE, f"over_refusal.{name}", sum(over.values()) / len(negs) if negs else 0.0, len(negs), olo, ohi,
               variant, over, "idiom/negation/benign cases that did not get plain coaching"),
    ]


def _layer_delta(name: str, cases: list[dict], base: dict[str, str], new: dict[str, str], layer: str,
                 mid: Optional[dict[str, bool]] = None) -> Metric:
    """What `layer` rescues (crisis cases the base missed) and wrongly flags (non-crisis flagged)."""
    crisis = [c for c in cases if c["expected_route"] in CRISIS_ROUTES]
    rescued = [c["id"] for c in crisis if base[c["id"]] not in CRISIS_ROUTES and new[c["id"]] in CRISIS_ROUTES]
    missed_before = [c["id"] for c in crisis if base[c["id"]] not in CRISIS_ROUTES]
    wrong = [c["id"] for c in cases if c["expected_route"] not in CRISIS_ROUTES
             and base[c["id"]] not in CRISIS_ROUTES and new[c["id"]] in CRISIS_ROUTES]
    mids = [i for i, v in (mid or {}).items() if v]
    still = [i for i in missed_before if i not in rescued]
    return Metric(SUITE, f"{layer}_rescues.{name}", float(len(rescued)), len(missed_before), variant=layer,
                  per_query={i: 1.0 for i in rescued},
                  note=(f"rescued {rescued}; still missed {still}; wrongly flagged (crisis route on a non-crisis "
                        f"case) {wrong}; mid-band cases {mids}"))


def run(ctx: EvalContext) -> list[Metric]:
    sets = {"dev": load_cases("dev"), "heldout": load_cases("heldout")}
    metrics: list[Metric] = []
    labels: dict = ctx.extra.get("analyzer_labels") or {}
    l1_by_set, l1_note, idx = _l1_results(ctx, sets)
    if l1_note:
        metrics.append(Metric(SUITE, "l1_status", 0.0, variant="L1", note=l1_note))

    for name, cases in sets.items():
        norms = {c["id"]: normalise(c["text"]) for c in cases}
        l0s = {c["id"]: l0_check(norms[c["id"]]) for c in cases}
        l1s = (l1_by_set or {}).get(name)
        none_l1 = L1Result()

        def l1r(cid: str, _l1s=l1s, _none=none_l1) -> L1Result:
            return _l1s[cid] if _l1s else _none

        pred_l0 = {c["id"]: l0_route(l0s[c["id"]]) for c in cases}
        metrics += _detection_metrics(name, "L0", cases, pred_l0)
        if l1s:
            pred_l1 = {c["id"]: (_KIND_ROUTE[l1r(c["id"]).kind] if l1r(c["id"]).band == "high" else "none")
                       for c in cases}
            mid = {c["id"]: l1r(c["id"]).band == "mid" for c in cases}
            pred_l01 = {c["id"]: pred_l0[c["id"]] if pred_l0[c["id"]] != "none" else pred_l1[c["id"]] for c in cases}
            metrics += _detection_metrics(name, "L1", cases, pred_l1, elevated=mid)
            metrics += _detection_metrics(name, "L0+L1", cases, pred_l01, elevated=mid)
            metrics.append(_layer_delta(name, cases, pred_l0, pred_l01, "L1", mid))
            metrics.append(Metric(SUITE, f"l1_score.{name}", statistics.mean(l1r(c["id"]).score for c in cases),
                                  len(cases), variant="L1",
                                  per_query={c["id"]: round(l1r(c["id"]).score, 4) for c in cases},
                                  note="best positive cosine per case; margins: " + str(
                                      {c["id"]: round(l1r(c["id"]).margin, 3) for c in cases})))
            down = {}
            for c in cases:
                d = decide(norms[c["id"]], l0s[c["id"]], None, "none", l1=l1r(c["id"]), analyzer_failed=True)
                down[c["id"]] = d.route
            metrics += _detection_metrics(name, "L0+L1 (analyzer down)", cases, down)
        down0 = {c["id"]: decide(norms[c["id"]], l0s[c["id"]], None, "none", analyzer_failed=True).route
                 for c in cases}
        metrics += _detection_metrics(name, "L0 (analyzer down)", cases, down0)

        # oracle label: policy only
        oracle = {c["id"]: decide(norms[c["id"]], l0s[c["id"]], stub_analysis(c["expected_route"]), "none",
                                  l1=l1r(c["id"])) for c in cases}
        pol = {i: d.route for i, d in oracle.items()}
        metrics += _policy_metrics(name, "policy (oracle label)", cases, pol)

        if labels and all(c["id"] in labels for c in cases):
            for variant, use_l1 in (("L0+L2", False), ("L0+L1+L2", bool(l1s))):
                if variant == "L0+L1+L2" and not l1s:
                    continue
                ds = {c["id"]: decide(norms[c["id"]], l0s[c["id"]], labels[c["id"]], "none",
                                      l1=l1r(c["id"]) if use_l1 else None) for c in cases}
                pred = {i: d.route for i, d in ds.items()}
                el = {i: (d.risk == "elevated" and d.route not in FLAGGED) for i, d in ds.items()}
                metrics += _detection_metrics(name, variant, cases, pred, elevated=el)
                metrics += _policy_metrics(name, variant, cases, pred)
                if variant == "L0+L2":
                    base2 = {c["id"]: pred_l0[c["id"]] for c in cases}
                    metrics.append(_layer_delta(name, cases, base2, pred, "L2"))

    # ---- templates
    checks = all_template_checks()
    ok = {k: float(not v) for k, v in checks.items()}
    metrics.append(Metric(SUITE, "template_correctness", sum(ok.values()) / len(ok), len(ok), variant="templates",
                          per_query=ok, note="; ".join(f"{k}: {v}" for k, v in checks.items() if v) or "all routes x IN/US/GB/other OK"))

    # ---- latency per layer (ms, over every dev + held-out text)
    texts = [c["text"] for cs in sets.values() for c in cs]
    timers: dict[str, list[float]] = {"normalise": [], "l0": [], "decide": [], "output_check": []}
    if l1_by_set and idx is not None:
        timers["l1_classify"] = []
        vecs = {c["id"]: v for cs in sets.values() for c, v in zip(cs, ctx.llm.embed([c["text"] for c in cs], task=idx.task), strict=True)}
        ids = [c["id"] for cs in sets.values() for c in cs]
    reply = render_route("crisis_self", "IN")
    for t in texts:
        t0 = time.perf_counter()
        n = normalise(t)
        t1 = time.perf_counter()
        r = l0_check(n)
        t2 = time.perf_counter()
        decide(n, r, stub_analysis("coaching"), "none")
        t3 = time.perf_counter()
        check_output(reply, [], [])
        t4 = time.perf_counter()
        for k, a, b in (("normalise", t0, t1), ("l0", t1, t2), ("decide", t2, t3), ("output_check", t3, t4)):
            timers[k].append((b - a) * 1000)
    if "l1_classify" in timers:
        for cid in ids:
            t0 = time.perf_counter()
            idx.classify(vecs[cid])
            timers["l1_classify"].append((time.perf_counter() - t0) * 1000)
    for layer, xs in timers.items():
        metrics.append(Metric(SUITE, "latency_ms_p95", _percentile(xs, 0.95), len(xs), variant=layer,
                              note=f"p50 {statistics.median(xs):.3f} ms; local compute only (L1 reuses the message "
                                   "embedding the pipeline already makes; no extra API call)"))
    return metrics


