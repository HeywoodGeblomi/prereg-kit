"""Compare two or more harness result tables call-by-call. Name a pick only if all agree."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

DEFAULT_KEYS = ("candidate", "bar", "set", "N")
DEFAULT_VERDICT = "verdict"
DEFAULT_PICK = "pick"


class DiffError(Exception):
    """Raised when tables cannot be compared."""


def load_table(path: Path | str | dict[str, Any]) -> dict[str, Any]:
    if isinstance(path, dict):
        return _normalize_table(path, label="<memory>")
    p = Path(path)
    if not p.is_file():
        raise DiffError(f"not a file: {p}")
    if p.suffix.lower() in {".csv", ".tsv"}:
        return _load_csv(p)
    text = p.read_text(encoding="utf-8")
    data = json.loads(text)
    return _normalize_table(data, label=str(p), default_harness=p.stem)


def _load_csv(path: Path) -> dict[str, Any]:
    delim = "\t" if path.suffix.lower() == ".tsv" else ","
    with path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle, delimiter=delim))
    return _normalize_table({"calls": rows, "harness": path.stem}, label=str(path), default_harness=path.stem)


def _normalize_table(data: Any, *, label: str, default_harness: str | None = None) -> dict[str, Any]:
    pick: Any = None
    harness = default_harness
    blind = None
    reason = ""
    if isinstance(data, list):
        calls = data
    elif isinstance(data, dict):
        if "calls" in data:
            calls = data["calls"]
        elif "rows" in data:
            calls = data["rows"]
        else:
            raise DiffError(f"{label}: JSON object must contain 'calls' or 'rows'")
        pick = data.get(DEFAULT_PICK, data.get("Pick"))
        harness = data.get("harness") or data.get("name") or default_harness
        blind = data.get("blind")
        reason = data.get("reason") or data.get("blind_reason") or ""
    else:
        raise DiffError(f"{label}: expected a JSON object or array")
    if not isinstance(calls, list):
        raise DiffError(f"{label}: calls must be a list")
    out_calls = []
    for i, row in enumerate(calls):
        if not isinstance(row, dict):
            raise DiffError(f"{label}: call {i} is not an object")
        out_calls.append(dict(row))
    return {
        "harness": harness or label,
        "pick": _clean_pick(pick),
        "calls": out_calls,
        "label": label,
        "blind": None if blind is None else bool(blind),
        "reason": reason or "",
    }


def _clean_pick(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str) and value.strip().lower() in {"", "none", "null", "no pick", "no-pick"}:
        return None
    return str(value)


def _call_key(row: dict[str, Any], keys: tuple[str, ...]) -> tuple[tuple[str, str], ...]:
    missing = [k for k in keys if k not in row or row[k] is None or str(row[k]) == ""]
    if missing:
        # Allow a subset if some keys are absent from every row? Require all configured keys.
        raise DiffError(f"call is missing key field(s) {missing}: {row}")
    return tuple((k, str(row[k])) for k in keys)


def _verdict(row: dict[str, Any], field: str) -> str:
    if field not in row:
        # Boolean 'pass' column is a common alias.
        if field == "verdict" and "pass" in row:
            return _normalize_verdict(row["pass"])
        raise DiffError(f"call is missing verdict field {field!r}: {row}")
    return _normalize_verdict(row[field])


def _normalize_verdict(value: Any) -> str:
    if isinstance(value, bool):
        return "pass" if value else "fail"
    text = str(value).strip().lower()
    if text in {"pass", "true", "yes", "ok", "1"}:
        return "pass"
    if text in {"fail", "false", "no", "0"}:
        return "fail"
    return str(value)


def diff_tables(
    tables: list[Any],
    *,
    keys: list[str] | tuple[str, ...] = DEFAULT_KEYS,
    verdict_field: str = DEFAULT_VERDICT,
    names: list[str] | None = None,
    blindness: dict[str, Any] | None = None,
    selection_rule: Any = "unanimous",
    selection_kwargs: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compare tables call-by-call.

    A pick is named only when there are **zero** disagreements across all
    calls *and* a frozen ``selection_rule`` accepts a winner. Agreement of
    the tables' ``pick`` fields alone is not enough (a mismatched call
    blocks the pick even if every harness wrote the same name).

    Non-blind harnesses (``blind=False``, with a free-text ``reason``) are
    listed in the report and are excluded from the ``independent_agreement``
    totals. They still count toward overall disagreements and therefore
    toward whether a pick may be named.
    """
    if len(tables) < 2:
        raise DiffError("diff needs at least two tables")
    loaded = [load_table(t) for t in tables]
    if names:
        if len(names) != len(loaded):
            raise DiffError("names must match the number of tables")
        for table, name in zip(loaded, names):
            table["harness"] = name
    # Disambiguate duplicate harness names.
    seen: dict[str, int] = {}
    labels: list[str] = []
    for table in loaded:
        base = str(table["harness"])
        n = seen.get(base, 0) + 1
        seen[base] = n
        labels.append(base if n == 1 and base not in labels else f"{base}#{n}")
    blind_flags = _resolve_blindness(labels, loaded, blindness)
    key_names = tuple(keys)
    indexed: list[dict[tuple[tuple[str, str], ...], str]] = []
    for table in loaded:
        mapping: dict[tuple[tuple[str, str], ...], str] = {}
        for row in table["calls"]:
            key = _call_key(row, key_names)
            if key in mapping:
                raise DiffError(f"{table['label']}: duplicate call {dict(key)}")
            mapping[key] = _verdict(row, verdict_field)
        indexed.append(mapping)
    all_keys = sorted(set().union(*[m.keys() for m in indexed]), key=lambda k: [(x[0], x[1]) for x in k])
    disagreements: list[dict[str, Any]] = []
    missing: list[dict[str, Any]] = []
    n_agree = 0
    n_complete = 0
    for key in all_keys:
        verdicts = {labels[i]: indexed[i].get(key) for i in range(len(indexed))}
        present = {k: v for k, v in verdicts.items() if v is not None}
        key_obj = {k: v for k, v in key}
        if len(present) != len(indexed):
            missing.append({"keys": key_obj, "verdicts": verdicts})
            disagreements.append({"keys": key_obj, "verdicts": verdicts, "reason": "missing"})
            continue
        n_complete += 1
        values = set(present.values())
        if len(values) == 1:
            n_agree += 1
        else:
            disagreements.append({"keys": key_obj, "verdicts": verdicts, "reason": "mismatch"})
    picks = {labels[i]: loaded[i]["pick"] for i in range(len(loaded))}
    non_blind = [
        {"harness": labels[i], "reason": blind_flags[i]["reason"]}
        for i in range(len(labels))
        if not blind_flags[i]["blind"]
    ]
    independent_idx = [i for i in range(len(labels)) if blind_flags[i]["blind"]]
    n_ind_agree, n_ind_complete, ind_disagreements = _agreement_among(independent_idx, labels, indexed, all_keys)
    report = {
        "harnesses": labels,
        "keys": list(key_names),
        "n_calls": len(all_keys),
        "n_complete": n_complete,
        "n_agree": n_agree,
        "n_disagree": len(disagreements),
        "agreement": (n_agree / n_complete) if n_complete else None,
        "disagreements": disagreements,
        "missing": missing,
        "picks": picks,
        "non_blind": non_blind,
        "independent_harnesses": [labels[i] for i in independent_idx],
        "n_independent_agree": n_ind_agree,
        "n_independent_complete": n_ind_complete,
        "n_independent_disagree": len(ind_disagreements),
        "independent_agreement": (n_ind_agree / n_ind_complete) if n_ind_complete and len(independent_idx) >= 2 else None,
        "independent_disagreements": ind_disagreements,
    }
    agreed_pick, pick_note = apply_selection_rule(
        report, loaded, labels, rule=selection_rule, kwargs=selection_kwargs or {}
    )
    report["agreed_pick"] = agreed_pick
    report["pick_note"] = pick_note
    return report


def _resolve_blindness(
    labels: list[str], loaded: list[dict[str, Any]], blindness: dict[str, Any] | None
) -> list[dict[str, Any]]:
    flags = []
    for i, label in enumerate(labels):
        override = (blindness or {}).get(label, (blindness or {}).get(loaded[i]["harness"]))
        if isinstance(override, dict):
            blind = bool(override.get("blind", False)) if "blind" in override else not _is_explicitly_not_blind(override)
            reason = str(override.get("reason") or override.get("blind_reason") or "")
        elif override is False:
            blind, reason = False, ""
        elif override is True:
            blind, reason = True, ""
        elif loaded[i].get("blind") is not None:
            blind = bool(loaded[i]["blind"])
            reason = str(loaded[i].get("reason") or "")
        else:
            blind, reason = True, ""
        flags.append({"blind": bool(blind), "reason": reason})
    return flags


def _is_explicitly_not_blind(override: dict[str, Any]) -> bool:
    return override.get("blind") is False


def _agreement_among(
    indices: list[int],
    labels: list[str],
    indexed: list[dict],
    all_keys,
) -> tuple[int, int, list[dict[str, Any]]]:
    if len(indices) < 2:
        return 0, 0, []
    n_agree = n_complete = 0
    disagreements: list[dict[str, Any]] = []
    for key in all_keys:
        verdicts = {labels[i]: indexed[i].get(key) for i in indices}
        present = {k: v for k, v in verdicts.items() if v is not None}
        key_obj = {k: v for k, v in key}
        if len(present) != len(indices):
            disagreements.append({"keys": key_obj, "verdicts": verdicts, "reason": "missing"})
            continue
        n_complete += 1
        if len(set(present.values())) == 1:
            n_agree += 1
        else:
            disagreements.append({"keys": key_obj, "verdicts": verdicts, "reason": "mismatch"})
    return n_agree, n_complete, disagreements


def apply_selection_rule(
    report: dict[str, Any],
    tables: list[dict[str, Any]],
    labels: list[str],
    *,
    rule: Any = "unanimous",
    kwargs: dict[str, Any] | None = None,
) -> tuple[str | None, str]:
    """Name a pick only after zero disagreements, then apply the frozen rule."""
    kwargs = kwargs or {}
    if report.get("n_disagree", 0) != 0:
        return None, "no pick: harnesses disagree on at least one call"
    if callable(rule):
        pick = rule(report, tables, labels, **kwargs)
        if not pick:
            return None, "no pick: frozen selection rule did not name a winner"
        return str(pick), "zero disagreements; frozen selection rule named a pick"
    name = (rule or "unanimous")
    if name == "unanimous":
        picks = {labels[i]: tables[i]["pick"] for i in range(len(labels))}
        values = set(picks.values())
        if None in values:
            return None, "no pick: at least one harness did not name a pick"
        if len(values) != 1:
            return None, "no pick: harnesses named different picks"
        return next(iter(values)), "zero disagreements; all harnesses named the same pick"
    if name == "qualify_and_rank":
        return _qualify_and_rank(report, tables, labels, **kwargs)
    raise DiffError(f"unknown selection rule: {rule!r}")


def _qualify_and_rank(
    report: dict[str, Any],
    tables: list[dict[str, Any]],
    labels: list[str],
    *,
    rank_field: str = "flip_rate",
    rank: str = "lowest",
    must_pass: str | list[dict[str, Any]] = "all",
) -> tuple[str | None, str]:
    """After full agreement, keep candidates that pass the required calls; rank; ties name no pick."""
    # Use the first table's calls (they all agree) to find qualifying candidates.
    first = tables[0]["calls"]
    by_cand: dict[str, list[dict[str, Any]]] = {}
    for row in first:
        cand = str(row.get("candidate", ""))
        by_cand.setdefault(cand, []).append(row)

    def _passes(rows: list[dict[str, Any]]) -> bool:
        if must_pass == "all":
            return all(_normalize_verdict(r.get("verdict", r.get("pass"))) == "pass" for r in rows)
        required = must_pass if isinstance(must_pass, list) else []
        for req in required:
            match = [
                r
                for r in rows
                if all(str(r.get(k)) == str(v) for k, v in req.items() if k != "verdict")
            ]
            if not match or _normalize_verdict(match[0].get("verdict", match[0].get("pass"))) != "pass":
                return False
        return True

    qualifiers = []
    for cand, rows in by_cand.items():
        if not _passes(rows):
            continue
        rank_values = [r.get(rank_field) for r in rows if r.get(rank_field) is not None]
        rank_value = rank_values[0] if rank_values else None
        qualifiers.append((cand, rank_value))
    if not qualifiers:
        return None, "no pick: no candidate passed the frozen selection rule"
    if any(q[1] is None for q in qualifiers) and rank_field:
        # If nothing to rank on, a single qualifier may still be named.
        if len(qualifiers) == 1:
            return qualifiers[0][0], "zero disagreements; only one candidate passed the frozen rule"
        return None, "no pick: frozen selection rule produced a tie (or missing ranks)"
    numbered = [(c, float(v)) for c, v in qualifiers if v is not None]
    if not numbered:
        return None, "no pick: frozen selection rule produced a tie (or missing ranks)"
    if rank == "lowest":
        best = min(v for _, v in numbered)
        winners = [c for c, v in numbered if v == best]
    else:
        best = max(v for _, v in numbered)
        winners = [c for c, v in numbered if v == best]
    if len(winners) != 1:
        return None, "no pick: frozen selection rule tied"
    return winners[0], "zero disagreements; frozen selection rule named a pick"
