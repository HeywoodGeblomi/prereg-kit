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


def test_count_rule_zero_of_414_passes_with_report_only_exact_bound():
    # Tater review #1: a perfect 0/414 T3-miss row must pass under the count rule
    # even though exact_upper(0, 414) > 0.
    assert exact_upper(0, 414) > 0
    result = check_rate_limit([0] * 414, [1] * 414, 0, rule="count", max_count=0)
    assert result["pass"] is True
    assert result["count_pass"] is True
    assert result["k"] == 0 and result["n"] == 414
    assert result["exact_upper_role"] == "report-only"
    assert result["exact_upper"] == pytest.approx(exact_upper(0, 414))
    # n == 0 still fails
    vacuous = check_rate_limit([], [], 0, rule="count", max_count=0)
    assert vacuous["pass"] is False and vacuous["vacuous"] is True
    # 1 miss fails the count rule
    miss = check_rate_limit([1] + [0] * 413, [1] * 414, 0, rule="count", max_count=0)
    assert miss["pass"] is False


def test_patient_and_record_clusters_both_required_and_seeded_per_unit():
    # Record clusters in unsorted order; helper must sort by string id.
    record_ids = ["r10", "r2", "r1"]
    record_e = [0, 1, 0]
    record_d = [10, 10, 10]
    patient_ids = ["p2", "p1"]
    patient_e = [1, 0]
    patient_d = [15, 15]
    combo = {"set": "practice", "candidate": "C2", "N": 200, "limit": "L1"}
    ok = check_rate_limit(
        limit=0.5,
        clusters={
            "record": (record_ids, record_e, record_d),
            "patient": (patient_ids, patient_e, patient_d),
        },
        require_patient_and_record=True,
        seed_spec=7,
        combination=combo,
        reps=200,
        strict=True,
    )
    assert "patient" in ok["bootstraps"] and "record" in ok["bootstraps"]
    assert ok["bootstraps"]["patient"]["cluster_unit"] == "patient"
    assert ok["bootstraps"]["record"]["cluster_unit"] == "record"
    assert ok["bootstraps"]["patient"]["fallback"] is False
    # A cluster that is clearly over the limit fails the AND.
    bad = check_rate_limit(
        limit=0.05,
        clusters={
            "record": (["r1"], [0], [20]),
            "patient": (["p1"], [20], [20]),
        },
        require_patient_and_record=True,
        seed_spec=7,
        combination=combo,
        reps=200,
        strict=True,
    )
    assert bad["exact_pass"] is False or bad["bootstraps"]["patient"]["pass"] is False
    assert bad["pass"] is False


def test_cluster_sort_order_is_pinned_string_ids():
    from preregkit.stats import combination_seed, sort_clusters

    ids, e, d = sort_clusters(["r10", "r2", "r1"], [7, 3, 1], [10, 10, 10])
    assert ids == ["r1", "r10", "r2"]
    assert e == [1, 7, 3]
    # Same seed and same logical clusters in different input order => same upper.
    a = clustered_bootstrap_upper(
        [7, 3, 1], [10, 10, 10], cluster_ids=["r10", "r2", "r1"], seed=7, reps=500
    )
    b = clustered_bootstrap_upper(
        [1, 7, 3], [10, 10, 10], cluster_ids=["r1", "r10", "r2"], seed=7, reps=500
    )
    assert a["upper"] == b["upper"]
    # Mix mode changes the seed across cluster units.
    s_rec = combination_seed("mix:7", combination={"set": "A", "candidate": "C1", "N": 8, "limit": "L1"}, cluster_unit="record")
    s_pat = combination_seed("mix:7", combination={"set": "A", "candidate": "C1", "N": 8, "limit": "L1"}, cluster_unit="patient")
    assert s_rec != s_pat
    assert combination_seed(7) == 7


def test_flag_rule_ties_unflagged_and_lowest_cutoff():
    from preregkit.stats import flag_rate, is_flagged, lowest_cutoff

    assert is_flagged(1.0, 1.0) is False  # tie
    assert is_flagged(1.01, 1.0) is True
    scores = [0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9]  # 10 normal windows
    # 5% of 10 is 0.5, so at most 0 flags if we need <= 0.05? 1/10 = 0.1 > 0.05, so 0 flags.
    c = lowest_cutoff(scores, 0.05)
    assert flag_rate(scores, c) <= 0.05
    assert all(not is_flagged(s, c) or flag_rate(scores, c) <= 0.05 for s in scores)
    # At 0.20 we may flag up to 2 of 10.
    c2 = lowest_cutoff(scores, 0.20)
    assert flag_rate(scores, c2) <= 0.20
    # The lowest such c should be as small as possible: flag as many as allowed.
    smaller = min(scores) - 1
    if flag_rate(scores, smaller) <= 0.20:
        assert c2 == smaller
    else:
        assert flag_rate(scores, c2 - 1e-9) > 0.20 or c2 in scores


def test_fallback_flag_and_strict_mode(monkeypatch):
    from preregkit import stats as stats_mod
    from preregkit.stats import exact_upper_report

    report = exact_upper_report(2, 80)
    assert report["fallback"] is False
    assert report["engine"] == "scipy"
    boot = clustered_bootstrap_upper([0, 1], [10, 10], seed=7, reps=50, strict=True)
    assert boot["fallback"] is False
    checked = check_rate_limit([0, 0], [50, 50], 0.05, seed=7, reps=50, strict=True)
    assert checked["fallback"] is False

    def no_scipy(q, a, b):
        return None

    monkeypatch.setattr(stats_mod, "_scipy_beta_ppf", no_scipy)
    fb = exact_upper_report(2, 80)
    assert fb["fallback"] is True
    assert fb["engine"] == "stdlib"
    with pytest.raises(stats_mod.StatsError, match="strict mode requires scipy"):
        exact_upper_report(2, 80, strict=True)


def test_sort_clusters_integer_ids_numeric_order():
    import pytest
    from preregkit.stats import StatsError, sort_clusters

    ids, e, d = sort_clusters([10, 2, 1], [7, 3, 1], [10, 20, 30])
    assert ids == ["1", "2", "10"] and e == [1, 3, 7] and d == [30, 20, 10]
    ids, _, _ = sort_clusters(["10", "2", "1"], [0, 0, 0], [1, 1, 1])
    assert ids == ["1", "10", "2"]  # strings stay string-sorted (documented)
    with pytest.raises(StatsError, match="mix"):
        sort_clusters([1, "2"], [0, 0], [1, 1])
