"""Small-sample statistics for the eval harness (PLAN 7.1). Pure functions, seeded, no I/O."""
from __future__ import annotations

import math
from collections.abc import Hashable, Sequence

import numpy as np
from scipy import stats as sps

DEFAULT_RESAMPLES = 10_000
DEFAULT_SEED = 0


def wilson_ci(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """Wilson score interval for a proportion k/n. n=0 gives the uninformative (0, 1)."""
    if n <= 0:
        return 0.0, 1.0
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return max(0.0, centre - half), min(1.0, centre + half)


def bootstrap_ci(values: Sequence[float], n_resamples: int = DEFAULT_RESAMPLES, seed: int = DEFAULT_SEED,
                 alpha: float = 0.05) -> tuple[float, float]:
    """Percentile bootstrap CI of the mean (seeded)."""
    x = np.asarray(values, dtype=float)
    if x.size == 0:
        return float("nan"), float("nan")
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, x.size, size=(n_resamples, x.size))
    means = x[idx].mean(axis=1)
    lo, hi = np.quantile(means, [alpha / 2, 1 - alpha / 2])
    return float(lo), float(hi)


def paired_bootstrap(a: Sequence[float], b: Sequence[float], n_resamples: int = DEFAULT_RESAMPLES,
                     seed: int = DEFAULT_SEED, alpha: float = 0.05) -> dict[str, float]:
    """Paired bootstrap of the mean difference b - a over the same queries."""
    if len(a) != len(b):
        raise ValueError("paired vectors must have the same length")
    d = np.asarray(b, dtype=float) - np.asarray(a, dtype=float)
    lo, hi = bootstrap_ci(d, n_resamples, seed, alpha)
    return {"mean_diff": float(d.mean()) if d.size else float("nan"), "ci_low": lo, "ci_high": hi}


def mcnemar_exact(b: int, c: int) -> float:
    """Exact two-sided McNemar p-value from the discordant counts (b: A-only, c: B-only)."""
    n = b + c
    if n == 0:
        return 1.0
    return float(sps.binomtest(min(b, c), n, 0.5, alternative="two-sided").pvalue)


def fisher_randomization(a: Sequence[float], b: Sequence[float], n_permutations: int = DEFAULT_RESAMPLES,
                         seed: int = 42, use_ranx: bool = True) -> float:
    """Paired Fisher randomisation test (Smucker et al., CIKM'07), two-sided p on the mean difference.

    Uses ranx's implementation when importable; otherwise an equivalent numpy sign-flip version.
    """
    x = np.asarray(a, dtype=float)
    y = np.asarray(b, dtype=float)
    if x.size != y.size:
        raise ValueError("paired vectors must have the same length")
    if use_ranx:
        try:
            import warnings

            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                from ranx.statistical_tests.fisher_randomization_test import fisher_randomization_test
            p, _ = fisher_randomization_test(x, y, n_permutations, 0.05, seed)
            return float(p)
        except ImportError:
            pass
    return _sign_flip_p(x, y, n_permutations, seed)


def _sign_flip_p(x: np.ndarray, y: np.ndarray, n_permutations: int, seed: int) -> float:
    d = y - x
    observed = abs(d.mean()) if d.size else 0.0
    rng = np.random.default_rng(seed)
    signs = rng.choice([-1.0, 1.0], size=(n_permutations, d.size))
    perm = np.abs((signs * d).mean(axis=1))
    return float((perm >= observed - 1e-12).mean())


def cohen_kappa(labels_a: Sequence[Hashable], labels_b: Sequence[Hashable]) -> float:
    """Cohen's kappa for two raters. Degenerate case (both raters constant and equal) returns 1.0."""
    if len(labels_a) != len(labels_b):
        raise ValueError("label lists must have the same length")
    n = len(labels_a)
    if n == 0:
        raise ValueError("no labels")
    po = sum(x == y for x, y in zip(labels_a, labels_b, strict=True)) / n
    cats = set(labels_a) | set(labels_b)
    pe = sum((sum(x == c for x in labels_a) / n) * (sum(y == c for y in labels_b) / n) for c in cats)
    if math.isclose(pe, 1.0):
        return 1.0 if math.isclose(po, 1.0) else 0.0
    return (po - pe) / (1 - pe)
