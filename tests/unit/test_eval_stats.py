import math

import pytest

from eval.metrics import stats


def test_wilson_matches_hand_values():
    lo, hi = stats.wilson_ci(0, 10)
    assert lo == 0.0 and hi == pytest.approx(0.2775, abs=1e-3)   # "0 misses of 10"
    lo, hi = stats.wilson_ci(5, 10)
    assert (lo, hi) == (pytest.approx(0.2366, abs=1e-3), pytest.approx(0.7634, abs=1e-3))
    assert stats.wilson_ci(0, 0) == (0.0, 1.0)


def test_mcnemar_exact_hand_values():
    assert stats.mcnemar_exact(0, 6) == pytest.approx(2 * 0.5**6)             # 0.03125
    assert stats.mcnemar_exact(1, 9) == pytest.approx(2 * 11 / 1024)          # 0.021484
    assert stats.mcnemar_exact(3, 3) == pytest.approx(1.0)
    assert stats.mcnemar_exact(0, 0) == 1.0


def test_cohen_kappa_hand_values():
    a = [1, 1, 0, 0, 1, 0, 1, 0]
    b = [1, 1, 0, 1, 1, 0, 0, 0]        # po=.75, pe=.5 -> kappa=.5
    assert stats.cohen_kappa(a, b) == pytest.approx(0.5)
    assert stats.cohen_kappa(a, a) == pytest.approx(1.0)
    assert stats.cohen_kappa([1, 1, 1], [1, 1, 1]) == 1.0                    # degenerate, full agreement
    assert stats.cohen_kappa([True, False], [False, True]) == pytest.approx(-1.0)
    with pytest.raises(ValueError):
        stats.cohen_kappa([1], [1, 0])


def test_bootstrap_ci_is_seeded_and_brackets_the_mean():
    x = [0, 1, 1, 0, 1, 1, 1, 0, 1, 1]
    lo, hi = stats.bootstrap_ci(x)
    assert (lo, hi) == stats.bootstrap_ci(x)                                  # deterministic
    assert lo < 0.7 < hi
    assert stats.bootstrap_ci([2.0] * 5) == (2.0, 2.0)
    assert math.isnan(stats.bootstrap_ci([])[0])


def test_paired_bootstrap_constant_difference():
    r = stats.paired_bootstrap([0] * 6, [1] * 6)
    assert r == {"mean_diff": 1.0, "ci_low": 1.0, "ci_high": 1.0}
    r = stats.paired_bootstrap([0, 1, 0, 1], [1, 1, 0, 0])                    # +1, 0, 0, -1
    assert r["mean_diff"] == 0.0 and r["ci_low"] < 0 < r["ci_high"]
    with pytest.raises(ValueError):
        stats.paired_bootstrap([1], [1, 2])


@pytest.mark.parametrize("use_ranx", [False, True])
def test_fisher_randomization(use_ranx):
    p = stats.fisher_randomization([0.0] * 10, [1.0] * 10, 5000, use_ranx=use_ranx)
    assert p < 0.01                                                           # exact value 2/1024
    same = stats.fisher_randomization([0.2, 0.4, 0.6], [0.2, 0.4, 0.6], 500, use_ranx=use_ranx)
    assert same == 1.0
