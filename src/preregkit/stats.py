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


def exact_upper(k: int, n: int, conf: float = CONF_DEFAULT, *, strict: bool = False) -> float:
    """One-sided exact (Clopper-Pearson) upper bound at confidence ``conf``.

    This is the ``conf`` quantile of Beta(k + 1, n - k). Returns 1.0 when
    ``k == n``, and NaN when ``n == 0``. Uses SciPy when it is installed,
    otherwise a standard-library inverse of the regularized incomplete beta
    (marked ``fallback`` on report helpers). ``strict=True`` requires SciPy
    (the closed form for k == 0 is exact and is allowed in strict mode).
    """
    return exact_upper_report(k, n, conf=conf, strict=strict)["exact_upper"]


def exact_upper_report(k: int, n: int, conf: float = CONF_DEFAULT, *, strict: bool = False) -> dict:
    """Like ``exact_upper``, but also reports the engine and a ``fallback`` flag."""
    k = int(k)
    n = int(n)
    if n < 0:
        raise StatsError("n must be >= 0")
    if not 0.0 < conf < 1.0:
        raise StatsError("conf must be in (0, 1)")
    if n == 0:
        return {"exact_upper": float("nan"), "fallback": False, "engine": "closed"}
    if not 0 <= k <= n:
        raise StatsError("need 0 <= k <= n")
    if k == n:
        return {"exact_upper": 1.0, "fallback": False, "engine": "closed"}
    if k == 0:
        # Closed form: Beta(1, n) quantile is 1 - (1-conf)**(1/n)
        return {
            "exact_upper": 1.0 - (1.0 - conf) ** (1.0 / n),
            "fallback": False,
            "engine": "closed",
        }
    sci = _scipy_beta_ppf(conf, k + 1, n - k)
    if sci is not None:
        return {"exact_upper": sci, "fallback": False, "engine": "scipy"}
    if strict:
        raise StatsError("strict mode requires scipy for exact_upper")
    return {"exact_upper": _beta_ppf(conf, k + 1, n - k), "fallback": True, "engine": "stdlib"}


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
    seed: int | None = None,
    reps: int = BOOT_REPS,
    percentile: float = BOOT_PERCENTILE,
    cluster_ids: Sequence[Any] | None = None,
    seed_spec: Any = None,
    combination: dict[str, Any] | None = None,
    cluster_unit: str | None = None,
    strict: bool = False,
) -> dict[str, Any]:
    """Clustered bootstrap upper bound for a rate, with a fresh ``default_rng(seed)``.

    For each replicate, clusters are resampled with replacement:
    ``idx = rng.integers(0, R, size=R)``, ``rate = sum(err[idx]) / sum(den[idx])``.
    Replicates with a zero denominator are dropped and counted. The upper bound
    is the given percentile (default 95) of the kept rates, using NumPy's linear
    percentile when NumPy is installed.

    ``seed`` is passed to ``numpy.random.default_rng`` when NumPy is available.
    Without NumPy a standard-library engine is used; it is deterministic for a
    given seed but is **not** bit-identical to NumPy's PCG64 generator, and the
    result is marked ``fallback=True``. ``strict=True`` requires NumPy.

    If ``cluster_ids`` is provided, clusters are reordered by sorted string id
    (the pinned order) before resampling; zero-denominator clusters are kept.
    A ``seed_spec`` plus ``combination`` (set, candidate, N, limit) and
    ``cluster_unit`` produce a fresh RNG seed for that tuple; an integer spec
    uses the same base seed each time (a new generator is still created).
    """
    if cluster_ids is not None:
        cluster_ids, errors, dens = sort_clusters(cluster_ids, errors, dens)
    err_list = [int(x) for x in errors]
    den_list = [int(x) for x in dens]
    if len(err_list) != len(den_list):
        raise StatsError("errors and dens must have the same length")
    if reps <= 0:
        raise StatsError("reps must be positive")
    if not 0.0 < percentile <= 100.0:
        raise StatsError("percentile must be in (0, 100]")
    if seed is None:
        seed = combination_seed(
            seed_spec if seed_spec is not None else BOOT_SEED,
            combination=combination,
            cluster_unit=cluster_unit,
        )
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
            "fallback": False,
        }
    try:
        import numpy as np  # type: ignore

        result = _bootstrap_numpy(err_list, den_list, seed=seed, reps=reps, percentile=percentile)
        result["fallback"] = False
        if cluster_unit is not None:
            result["cluster_unit"] = cluster_unit
        return result
    except ImportError:
        if strict:
            raise StatsError("strict mode requires numpy for clustered_bootstrap_upper") from None
        result = _bootstrap_stdlib(err_list, den_list, seed=seed, reps=reps, percentile=percentile)
        result["fallback"] = True
        if cluster_unit is not None:
            result["cluster_unit"] = cluster_unit
        return result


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
    errors: Sequence[int] | Iterable[int] | None = None,
    dens: Sequence[int] | Iterable[int] | None = None,
    limit: float = 0.0,
    *,
    conf: float = CONF_DEFAULT,
    seed: int | None = None,
    seed_spec: Any = None,
    reps: int = BOOT_REPS,
    rule: str = "rate",
    max_count: int | None = None,
    clusters: dict[str, Any] | None = None,
    require_patient_and_record: bool = False,
    combination: dict[str, Any] | None = None,
    cluster_ids: Sequence[Any] | None = None,
    strict: bool = False,
) -> dict[str, Any]:
    """Error-limit check.

    ``rule="rate"`` (default): pass only if the exact upper bound AND every
    required clustered bootstrap upper bound are ``<= limit``. A bound that
    is not evaluable (n == 0, or every bootstrap replicate dropped) is a fail.

    ``rule="count"``: an L4-style count rule. Pass if ``n > 0`` and
    ``k <= max_count`` (default ``max_count`` is ``int(limit)``, typically 0).
    The exact bound is reported only and does not decide the pass. ``n == 0``
    fails (vacuous). A perfect 0/414 row with ``max_count=0`` therefore passes.

    When ``require_patient_and_record`` is true, both a ``patient`` and a
    ``record`` cluster bootstrap must pass, each with a fresh RNG seeded from
    ``seed_spec`` for the ``(set, candidate, N, limit, cluster_unit)`` tuple.
    ``clusters`` maps unit name to either ``(errors, dens)`` or
    ``(cluster_ids, errors, dens)``.
    """
    rule = str(rule).strip().lower()
    if rule not in {"rate", "count"}:
        raise StatsError("rule must be 'rate' or 'count'")
    if errors is not None and dens is not None:
        if cluster_ids is not None:
            cluster_ids, errors, dens = sort_clusters(cluster_ids, errors, dens)
        err_list = [int(x) for x in errors]
        den_list = [int(x) for x in dens]
        k = sum(err_list)
        n = sum(den_list)
    elif clusters:
        err_list, den_list, k, n = _k_n_from_clusters(clusters)
    else:
        raise StatsError("provide errors and dens, or clusters")

    exact_rep = exact_upper_report(k, n, conf=conf, strict=strict)
    upper = exact_rep["exact_upper"]
    rate = (k / n) if n else float("nan")
    fallback = bool(exact_rep["fallback"])

    if rule == "count":
        cap = int(limit) if max_count is None else int(max_count)
        count_pass = bool(n > 0 and k <= cap)
        return {
            "rule": "count",
            "k": k,
            "n": n,
            "rate": rate,
            "max_count": cap,
            "limit": cap,
            "conf": float(conf),
            "count_pass": count_pass,
            "vacuous": n == 0,
            "exact_upper": upper,
            "exact_upper_role": "report-only",
            "exact_pass": None,
            "fallback": fallback,
            "engine": exact_rep["engine"],
            "pass": count_pass,
        }

    exact_pass = bool(n > 0 and upper <= limit)
    boot_reports: dict[str, Any] = {}
    required_units: list[str] = []
    if require_patient_and_record:
        if not clusters or "patient" not in clusters or "record" not in clusters:
            raise StatsError(
                "require_patient_and_record needs clusters['patient'] and clusters['record']"
            )
        required_units = ["patient", "record"]
    elif clusters:
        required_units = list(clusters.keys())

    if required_units:
        all_boot_ok = True
        for unit in required_units:
            ids, e, d = _unpack_cluster(clusters[unit])
            boot = clustered_bootstrap_upper(
                e,
                d,
                seed_spec=seed_spec if seed_spec is not None else seed,
                reps=reps,
                cluster_ids=ids,
                combination=combination,
                cluster_unit=unit,
                strict=strict,
            )
            boot["pass"] = bool(boot["kept"] > 0 and boot["upper"] <= limit)
            boot_reports[unit] = boot
            fallback = fallback or bool(boot.get("fallback"))
            all_boot_ok = all_boot_ok and boot["pass"]
        boot_pass = all_boot_ok
        primary = boot_reports.get(required_units[0])
    else:
        boot = clustered_bootstrap_upper(
            err_list,
            den_list,
            seed=seed,
            seed_spec=seed_spec,
            reps=reps,
            cluster_ids=None,
            combination=combination,
            strict=strict,
        )
        boot_pass = bool(boot["kept"] > 0 and boot["upper"] <= limit)
        fallback = fallback or bool(boot.get("fallback"))
        primary = boot
        boot_reports = {"default": boot}

    return {
        "rule": "rate",
        "k": k,
        "n": n,
        "rate": rate,
        "limit": float(limit),
        "conf": float(conf),
        "exact_upper": upper,
        "exact_pass": exact_pass,
        "bootstrap": primary,
        "bootstraps": boot_reports,
        "bootstrap_pass": boot_pass,
        "fallback": fallback,
        "pass": bool(exact_pass and boot_pass),
    }


def combination_seed(
    spec: Any = BOOT_SEED,
    *,
    combination: dict[str, Any] | None = None,
    cluster_unit: str | None = None,
    set: Any = None,
    candidate: Any = None,
    N: Any = None,
    limit: Any = None,
) -> int:
    """Integer seed for a fresh RNG on one (set, candidate, N, limit, cluster_unit) tuple.

    An integer (or numeric string) spec uses that same base seed for every
    combination — a *new* generator is still created by the bootstrap helper
    on each call, matching the freeze pin of a fresh ``default_rng(7)`` per
    tuple. A spec of ``"mix"`` or ``{"base": 7, "mix": True}`` derives a
    deterministic per-tuple seed by hashing the base with the combination keys.
    """
    keys = {
        "set": _combo_get(combination, "set", set),
        "candidate": _combo_get(combination, "candidate", candidate),
        "N": _combo_get(combination, "N", N),
        "limit": _combo_get(combination, "limit", limit),
        "cluster_unit": cluster_unit,
    }
    base, mix = _parse_seed_spec(spec)
    if not mix:
        return int(base)
    from .hashutil import sha256_json

    material = {"base": int(base), **keys}
    digest = sha256_json(material)
    return int(digest[:16], 16) % (2**32)


def _parse_seed_spec(spec: Any) -> tuple[int, bool]:
    if spec is None:
        return BOOT_SEED, False
    if isinstance(spec, bool):
        raise StatsError("seed spec cannot be a boolean")
    if isinstance(spec, int):
        return int(spec), False
    if isinstance(spec, float) and spec.is_integer():
        return int(spec), False
    if isinstance(spec, str):
        text = spec.strip().lower()
        if text in {"mix", "derive", "hash"}:
            return BOOT_SEED, True
        if text.startswith("mix:"):
            return int(text.split(":", 1)[1]), True
        return int(text, 10), False
    if isinstance(spec, dict):
        base = int(spec.get("base", BOOT_SEED))
        mix = bool(spec.get("mix", False))
        return base, mix
    raise StatsError(f"unrecognized seed spec: {spec!r}")


def _combo_get(combination: dict[str, Any] | None, key: str, explicit: Any) -> Any:
    if explicit is not None:
        return explicit
    if combination and key in combination:
        return combination[key]
    return None


def sort_clusters(
    cluster_ids: Sequence[Any],
    errors: Sequence[int] | Iterable[int],
    dens: Sequence[int] | Iterable[int],
) -> tuple[list[str], list[int], list[int]]:
    """Return (ids, errors, dens) in the pinned order.

    Integer ids sort in ascending numeric order (1, 2, 10). String ids sort as
    strings ("1", "10", "2"), so zero-pad string ids if you want numeric
    order. A mix of integer and string ids is rejected. Ids are returned as
    strings either way.

    Zero-denominator clusters are kept. Ids must be unique. This is the order
    the bootstrap resamples; a different order with the same seed would change
    the upper bound, so callers should always pass ids through this helper
    (or pass ``cluster_ids=`` to ``clustered_bootstrap_upper``).
    """
    raw = list(cluster_ids)
    is_int = [isinstance(x, int) and not isinstance(x, bool) for x in raw]
    if any(is_int) and not all(is_int):
        raise StatsError("cluster ids must be all integers or all strings, not a mix")
    numeric = bool(raw) and all(is_int)
    ids = [str(x) for x in raw]
    err_list = [int(x) for x in errors]
    den_list = [int(x) for x in dens]
    if not (len(ids) == len(err_list) == len(den_list)):
        raise StatsError("cluster_ids, errors, and dens must have the same length")
    if len(set(ids)) != len(ids):
        raise StatsError("cluster ids must be unique")
    triples = sorted(zip(ids, err_list, den_list, strict=True), key=(lambda item: int(item[0])) if numeric else (lambda item: item[0]))
    return [t[0] for t in triples], [t[1] for t in triples], [t[2] for t in triples]


def is_flagged(score: float, cutoff: float) -> bool:
    """A window is flagged iff ``score > cutoff``. Ties at the cutoff stay unflagged."""
    return float(score) > float(cutoff)


def flag_rate(scores: Sequence[float], cutoff: float) -> float:
    if not scores:
        return float("nan")
    flags = sum(1 for s in scores if is_flagged(s, cutoff))
    return flags / len(list(scores))


def lowest_cutoff(normal_scores: Sequence[float], limit: float) -> float:
    """Lowest cutoff ``c`` whose normal-window flag rate (score > c) is ``<= limit``.

    Ties at ``c`` are unflagged. Candidate cutoffs are the unique normal
    scores (plus a value below the minimum, so a rate of 1 is considered).
    If ``normal_scores`` is empty, returns NaN. A valid cutoff always exists
    when there is at least one normal score, because ``c = max(scores)``
    flags nothing.
    """
    if not 0.0 <= float(limit) <= 1.0:
        raise StatsError("flag-rate limit must be in [0, 1]")
    values = [float(s) for s in normal_scores]
    if not values:
        return float("nan")
    unique = sorted(set(values))
    below = unique[0] - 1.0
    candidates = [below, *unique]
    ok = [c for c in candidates if flag_rate(values, c) <= limit]
    if not ok:
        return float("nan")
    return min(ok)


def _unpack_cluster(value: Any) -> tuple[list[str] | None, list[int], list[int]]:
    if not isinstance(value, (tuple, list)) or len(value) not in {2, 3}:
        raise StatsError("each cluster must be (errors, dens) or (ids, errors, dens)")
    if len(value) == 2:
        return None, [int(x) for x in value[0]], [int(x) for x in value[1]]
    ids = [str(x) for x in value[0]]
    return ids, [int(x) for x in value[1]], [int(x) for x in value[2]]


def _k_n_from_clusters(clusters: dict[str, Any]) -> tuple[list[int], list[int], int, int]:
    # Prefer record, then patient, then the first unit, for the overall k/n.
    for name in ("record", "patient", *clusters):
        if name in clusters:
            _, e, d = _unpack_cluster(clusters[name])
            return e, d, sum(e), sum(d)
    raise StatsError("clusters is empty")
