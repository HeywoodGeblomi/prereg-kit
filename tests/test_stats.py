from __future__ import annotations

import math

import pytest

from preregkit.stats import (
    StatsError,
    check_rate_limit,
    clustered_bootstrap_upper,
    exact_upper,
    regularized_incomplete_beta,
)

scipy = pytest.importorskip("scipy", reason="scipy present on the reference machine; skip comparison if missing")
numpy = pytest.importorskip("numpy")


def test_exact_upper_matches_scipy_and_closed_form():
    from scipy.stats import beta

    assert exact_upper(1, 1) == 1.0
    assert math.isnan(exact_upper(0, 0))
    closed = 1.0 - 0.05 ** (1.0 / 10)
    assert exact_upper(0, 10, 0.95) == pytest.approx(closed, rel=0, abs=1e-15)
    for k, n in [(1, 10), (2, 80), (5, 10), (7, 100), (0, 1), (19, 20), (50, 200)]:
        if k == n:
            continue
        expected = float(beta.ppf(0.95, k + 1, n - k))
        assert exact_upper(k, n, 0.95) == pytest.approx(expected, rel=0, abs=1e-10)


def test_stdlib_beta_fallback_agrees_with_scipy():
    from scipy.stats import beta

    from preregkit import stats as stats_mod

    for k, n in [(1, 10), (2, 80), (5, 10), (7, 100), (19, 20), (3, 50)]:
        fallback = stats_mod._beta_ppf(0.95, k + 1, n - k)
        expected = float(beta.ppf(0.95, k + 1, n - k))
        assert fallback == pytest.approx(expected, rel=0, abs=1e-10)


def test_incbeta_edges():
    assert regularized_incomplete_beta(0.0, 2, 3) == 0.0
    assert regularized_incomplete_beta(1.0, 2, 3) == 1.0
    with pytest.raises(StatsError):
        exact_upper(3, 2)
    with pytest.raises(StatsError):
        exact_upper(0, 5, conf=1.0)


def test_bootstrap_determinism_and_pin(monkeypatch=None):
    errors = [0, 1, 0, 1, 0]
    dens = [10, 10, 10, 10, 10]
    a = clustered_bootstrap_upper(errors, dens, seed=7, reps=1000)
    b = clustered_bootstrap_upper(errors, dens, seed=7, reps=1000)
    c = clustered_bootstrap_upper([0, 0, 0, 0, 5], [10, 10, 10, 10, 10], seed=7, reps=1000)
    assert a["engine"] == "numpy"
    assert a == b
    assert a["upper"] != c["upper"]
    # Recompute with a fresh default_rng(7) the same way the helper does.
    rng = numpy.random.default_rng(7)
    rates = []
    err = numpy.asarray(errors, dtype=numpy.int64)
    den = numpy.asarray(dens, dtype=numpy.int64)
    for _ in range(1000):
        idx = rng.integers(0, 5, size=5)
        total = int(den[idx].sum())
        if total == 0:
            continue
        rates.append(int(err[idx].sum()) / total)
    assert a["upper"] == float(numpy.percentile(rates, 95))
    assert a["kept"] == len(rates)


def test_bootstrap_zero_denominator_dropped_and_empty():
    empty = clustered_bootstrap_upper([], [], seed=7, reps=10)
    assert math.isnan(empty["upper"])
    assert empty["dropped"] == 10
    # All-zero dens: every rep dropped
    dropped = clustered_bootstrap_upper([0, 0], [0, 0], seed=7, reps=50)
    assert dropped["kept"] == 0
    assert dropped["dropped"] == 50
    assert math.isnan(dropped["upper"])


def test_check_rate_limit_pass_and_fail():
    # 0 errors in 200, well under 0.05
    ok = check_rate_limit([0, 0, 0, 0], [50, 50, 50, 50], 0.05, seed=7, reps=1000)
    assert ok["exact_pass"] and ok["bootstrap_pass"] and ok["pass"]
    # 20 errors in 40 is far above 0.05
    bad = check_rate_limit([5, 5, 5, 5], [10, 10, 10, 10], 0.05, seed=7, reps=1000)
    assert not bad["pass"]
    assert bad["exact_upper"] > 0.05
    # n == 0 is a fail
    vacuous = check_rate_limit([], [], 0.05, seed=7, reps=10)
    assert vacuous["pass"] is False
