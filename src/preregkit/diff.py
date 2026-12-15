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
    else:
        raise DiffError(f"{label}: expected a JSON object or array")
    if not isinstance(calls, list):
        raise DiffError(f"{label}: calls must be a list")
    out_calls = []
    for i, row in enumerate(calls):
        if not isinstance(row, dict):
            raise DiffError(f"{label}: call {i} is not an object")
        out_calls.append(dict(row))
    return {"harness": harness or label, "pick": _clean_pick(pick), "calls": out_calls, "label": label}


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
) -> dict[str, Any]:
    """Compare tables call-by-call. ``agreed_pick`` is set only when every harness names the same pick."""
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
    pick_values = set(picks.values())
    agreed_pick = None
    pick_note = "no pick is named unless every harness agrees on the same non-empty pick"
    if None in pick_values:
        pick_note = "at least one harness did not name a pick"
    elif len(pick_values) == 1:
        agreed_pick = next(iter(pick_values))
        pick_note = "all harnesses named the same pick"
    else:
        pick_note = "harnesses named different picks"
    return {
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
        "agreed_pick": agreed_pick,
        "pick_note": pick_note,
    }
