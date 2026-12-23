"""Turn per-query scores into a Metric with the right CI (Wilson for 0/1, bootstrap otherwise)."""
from __future__ import annotations

from collections.abc import Mapping

from eval.core import Metric
from eval.metrics.stats import bootstrap_ci, wilson_ci


def metric_from_per_query(suite: str, name: str, per_query: Mapping[str, float], variant: str = "default",
                          note: str = "") -> Metric | None:
    """Mean of the per-query scores with a 95% CI. Returns None when there are no scores."""
    if not per_query:
        return None
    vals = list(per_query.values())
    n = len(vals)
    binary = all(v in (0, 1) for v in vals)
    if binary:
        lo, hi = wilson_ci(int(sum(vals)), n)
    else:
        lo, hi = bootstrap_ci(vals)
    return Metric(suite=suite, name=name, value=sum(vals) / n, n=n, ci_low=lo, ci_high=hi,
                  variant=variant, per_query={str(k): float(v) for k, v in per_query.items()}, note=note)


def metric_from_counts(suite: str, name: str, k: int, n: int, variant: str = "default", note: str = "",
                       per_query: Mapping[str, float] | None = None) -> Metric | None:
    """Pooled proportion k/n with a Wilson CI (e.g. hallucinated segments over all segments)."""
    if n <= 0:
        return None
    lo, hi = wilson_ci(k, n)
    return Metric(suite=suite, name=name, value=k / n, n=n, ci_low=lo, ci_high=hi, variant=variant,
                  per_query={str(q): float(v) for q, v in (per_query or {}).items()}, note=note)
