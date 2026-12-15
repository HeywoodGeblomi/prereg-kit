"""Exact one-sided binomial upper bound and a clustered bootstrap for error-limit checks."""

from __future__ import annotations

import math
from typing import Any, Iterable, Sequence

CONF_DEFAULT = 0.95
BOOT_REPS = 10_000
BOOT_SEED = 7
BOOT_PERCENTILE = 95.0


class StatsError(Exception):
    """Raised when a bound or bootstrap cannot be computed from the inputs."""


def exact_upper(k: int, n: int, conf: float = CONF_DEFAULT) -> float:
    """One-sided exact (Clopper-Pearson) upper bound at confidence ``conf``.

    This is the ``conf`` quantile of Beta(k + 1, n - k). Returns 1.0 when
    ``k == n``, and NaN when ``n == 0``. Uses SciPy when it is installed,
    otherwise a standard-library inverse of the regularized incomplete beta.
    """
    k = int(k)
    n = int(n)
    if n < 0:
        raise StatsError("n must be >= 0")
    if n == 0:
        return float("nan")
    if not 0 <= k <= n:
        raise StatsError("need 0 <= k <= n")
    if not 0.0 < conf < 1.0:
        raise StatsError("conf must be in (0, 1)")
    if k == n:
        return 1.0
    if k == 0:
        # Closed form: Beta(1, n) quantile is 1 - (1-conf)**(1/n)
        return 1.0 - (1.0 - conf) ** (1.0 / n)
    sci = _scipy_beta_ppf(conf, k + 1, n - k)
    if sci is not None:
        return sci
    return _beta_ppf(conf, k + 1, n - k)


def _scipy_beta_ppf(q: float, a: int, b: int) -> float | None:
    try:
        from scipy.stats import beta  # type: ignore
    except ImportError:
        return None
    return float(beta.ppf(q, a, b))


def _log_beta(a: float, b: float) -> float:
    return math.lgamma(a) + math.lgamma(b) - math.lgamma(a + b)


def _betainc_cf(x: float, a: float, b: float, max_iter: int = 400, tol: float = 1e-16) -> float:
    """Continued fraction for the incomplete beta (Lentz's method)."""
    # Numerical Recipes / Cephes style even-odd recurrence.
    tiny = 1e-30
    qab = a + b
    qap = a + 1.0
    qam = a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < tiny:
        d = tiny
    d = 1.0 / d
    h = d
    for m in range(1, max_iter + 1):
        m2 = 2 * m
        # even step
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < tiny:
            d = tiny
        c = 1.0 + aa / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        h *= d * c
        # odd step
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < tiny:
            d = tiny
        c = 1.0 + aa / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < tol:
            return h
    return h


def regularized_incomplete_beta(x: float, a: float, b: float) -> float:
    """Regularized incomplete beta I_x(a, b)."""
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    if a <= 0.0 or b <= 0.0:
        raise StatsError("beta parameters must be positive")
    # Evaluate the continued fraction on the side that converges faster.
    flip = x > (a + 1.0) / (a + b + 2.0)
    if flip:
        x_use, a_use, b_use = 1.0 - x, b, a
    else:
        x_use, a_use, b_use = x, a, b
    log_front = (
        a_use * math.log(x_use)
        + b_use * math.log(1.0 - x_use)
        - math.log(a_use)
        - _log_beta(a_use, b_use)
    )
    front = math.exp(log_front)
    value = front * _betainc_cf(x_use, a_use, b_use)
    return 1.0 - value if flip else value


def _beta_ppf(q: float, a: float, b: float) -> float:
    """Inverse of I_x(a, b) by bisection (plus a Newton polish when the derivative is stable)."""
    if q <= 0.0:
        return 0.0
    if q >= 1.0:
        return 1.0
    lo, hi = 0.0, 1.0
    for _ in range(128):
        mid = 0.5 * (lo + hi)
        if regularized_incomplete_beta(mid, a, b) < q:
            lo = mid
        else:
            hi = mid
    return 0.5 * (lo + hi)


def clustered_bootstrap_upper(
    errors: Sequence[int] | Iterable[int],
    dens: Sequence[int] | Iterable[int],
    *,
    seed: int = BOOT_SEED,
    reps: int = BOOT_REPS,
    percentile: float = BOOT_PERCENTILE,
) -> dict[str, Any]:
    """Clustered bootstrap upper bound for a rate, with a fresh ``default_rng(seed)``.

    For each replicate, clusters are resampled with replacement:
    ``idx = rng.integers(0, R, size=R)``, ``rate = sum(err[idx]) / sum(den[idx])``.
    Replicates with a zero denominator are dropped and counted. The upper bound
    is the given percentile (default 95) of the kept rates, using NumPy's linear
    percentile when NumPy is installed.

    ``seed`` is passed to ``numpy.random.default_rng`` when NumPy is available.
    Without NumPy a standard-library engine is used; it is deterministic for a
    given seed but is **not** bit-identical to NumPy's PCG64 generator.
    """
    err_list = [int(x) for x in errors]
    den_list = [int(x) for x in dens]
    if len(err_list) != len(den_list):
        raise StatsError("errors and dens must have the same length")
    if reps <= 0:
        raise StatsError("reps must be positive")
    if not 0.0 < percentile <= 100.0:
        raise StatsError("percentile must be in (0, 100]")
    r_clusters = len(err_list)
    if r_clusters == 0:
        return {
            "R": 0,
            "upper": float("nan"),
            "dropped": int(reps),
            "kept": 0,
            "seed": int(seed),
            "reps": int(reps),
            "percentile": float(percentile),
            "engine": "none",
        }
    try:
        import numpy as np  # type: ignore

        return _bootstrap_numpy(err_list, den_list, seed=seed, reps=reps, percentile=percentile)
    except ImportError:
        return _bootstrap_stdlib(err_list, den_list, seed=seed, reps=reps, percentile=percentile)


def _bootstrap_numpy(
    errors: list[int], dens: list[int], *, seed: int, reps: int, percentile: float
) -> dict[str, Any]:
    import numpy as np  # type: ignore

    err = np.asarray(errors, dtype=np.int64)
    den = np.asarray(dens, dtype=np.int64)
    r_clusters = len(err)
    rng = np.random.default_rng(seed)
    rates = np.empty(reps, dtype=float)
    keep = np.zeros(reps, dtype=bool)
    for i in range(reps):
        idx = rng.integers(0, r_clusters, size=r_clusters)
        total = int(den[idx].sum())
        if total == 0:
            continue
        keep[i] = True
        rates[i] = int(err[idx].sum()) / total
    kept = rates[keep]
    upper = float(np.percentile(kept, percentile)) if kept.size else float("nan")
    return {
        "R": r_clusters,
        "upper": upper,
        "dropped": int(reps - kept.size),
        "kept": int(kept.size),
        "seed": int(seed),
        "reps": int(reps),
        "percentile": float(percentile),
        "engine": "numpy",
    }


def _percentile_linear(values: list[float], q: float) -> float:
    """NumPy-compatible linear percentile (method='linear')."""
    if not values:
        return float("nan")
    xs = sorted(values)
    n = len(xs)
    if n == 1:
        return float(xs[0])
    # numpy.percentile linear: index = (n-1) * q/100
    pos = (n - 1) * (q / 100.0)
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return float(xs[lo])
    weight = pos - lo
    return float(xs[lo] * (1.0 - weight) + xs[hi] * weight)


def _bootstrap_stdlib(
    errors: list[int], dens: list[int], *, seed: int, reps: int, percentile: float
) -> dict[str, Any]:
    import random

    r_clusters = len(errors)
    rng = random.Random(seed)
    kept_rates: list[float] = []
    for _ in range(reps):
        idx = [rng.randrange(r_clusters) for _ in range(r_clusters)]
        total = sum(dens[i] for i in idx)
        if total == 0:
            continue
        kept_rates.append(sum(errors[i] for i in idx) / total)
    upper = _percentile_linear(kept_rates, percentile) if kept_rates else float("nan")
    return {
        "R": r_clusters,
        "upper": upper,
        "dropped": int(reps - len(kept_rates)),
        "kept": int(len(kept_rates)),
        "seed": int(seed),
        "reps": int(reps),
        "percentile": float(percentile),
        "engine": "stdlib",
    }


def check_rate_limit(
    errors: Sequence[int] | Iterable[int],
    dens: Sequence[int] | Iterable[int],
    limit: float,
    *,
    conf: float = CONF_DEFAULT,
    seed: int = BOOT_SEED,
    reps: int = BOOT_REPS,
) -> dict[str, Any]:
    """Pass only if the exact upper bound AND the clustered bootstrap upper bound are <= ``limit``.

    A bound that is not evaluable (n == 0, or every bootstrap replicate dropped) is a fail.
    """
    err_list = [int(x) for x in errors]
    den_list = [int(x) for x in dens]
    k = sum(err_list)
    n = sum(den_list)
    upper = exact_upper(k, n, conf=conf)
    exact_pass = bool(n > 0 and upper <= limit)
    boot = clustered_bootstrap_upper(err_list, den_list, seed=seed, reps=reps)
    boot_pass = bool(boot["kept"] > 0 and boot["upper"] <= limit)
    rate = (k / n) if n else float("nan")
    return {
        "k": k,
        "n": n,
        "rate": rate,
        "limit": float(limit),
        "conf": float(conf),
        "exact_upper": upper,
        "exact_pass": exact_pass,
        "bootstrap": boot,
        "bootstrap_pass": boot_pass,
        "pass": bool(exact_pass and boot_pass),
    }
