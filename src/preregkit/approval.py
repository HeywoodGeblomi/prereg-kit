"""Approval records: a configured human approver's quoted words, plus source and time."""

from __future__ import annotations

from typing import Any

from .paths import STORE_META, init_store, now_iso, read_json, write_json
from pathlib import Path


class ApprovalError(Exception):
    """Raised when an approval is missing required fields or is not from the configured approver."""


def load_store_meta(store: Path | str) -> dict[str, Any]:
    path = Path(store).resolve() / STORE_META
    if not path.is_file():
        init_store(Path(store))
    return read_json(path)


def configured_approver(store: Path | str) -> str | None:
    meta = load_store_meta(store)
    value = meta.get("approver")
    if value is None or str(value).strip() == "":
        return None
    return str(value)


def set_approver(store: Path | str, name: str) -> str:
    text = str(name).strip()
    if not text:
        raise ApprovalError("approver name must be non-empty")
    store_path = init_store(Path(store))
    meta_path = store_path / STORE_META
    meta = read_json(meta_path) if meta_path.is_file() else {"version": 1, "tool": "preregkit"}
    meta["approver"] = text
    write_json(meta_path, meta)
    return text


def make_approval(
    store: Path | str,
    *,
    approver: str,
    quote: str,
    source: str,
    timestamp: str | None = None,
) -> dict[str, Any]:
    """Build an approval record. The quote is stored verbatim. Agents cannot approve.

    The ``approver`` must match the store's configured approver exactly (after
    surrounding whitespace is stripped from the name only).
    """
    if quote is None or str(quote) == "" or not str(quote).strip():
        raise ApprovalError("approval quote is required and is stored verbatim")
    if source is None or str(source) == "" or not str(source).strip():
        raise ApprovalError("approval source message reference is required")
    expected = configured_approver(store)
    if expected is None:
        raise ApprovalError(
            "no approver is configured on this store; set one with "
            "`preregkit config --approver NAME` before recording an approval "
            "(agents cannot approve)"
        )
    given = str(approver).strip()
    if given != expected:
        raise ApprovalError(
            f"approver {given!r} is not the configured approver {expected!r}; "
            "agents cannot approve"
        )
    return {
        "approver": expected,
        "quote": str(quote),  # verbatim: no trimming of the quoted words
        "source": str(source),
        "timestamp": timestamp or now_iso(),
    }


def optional_approval(
    store: Path | str | None,
    *,
    approver: str | None,
    quote: str | None,
    source: str | None,
    timestamp: str | None = None,
) -> dict[str, Any] | None:
    """Return an approval record if any approval field was provided, else None."""
    fields = (approver, quote, source)
    if all(v is None or str(v) == "" for v in fields):
        return None
    if store is None:
        raise ApprovalError("an approval requires a --store so the configured approver can be checked")
    if not approver or not quote or not source:
        raise ApprovalError("approval requires --approver, --approval-quote, and --approval-source")
    return make_approval(store, approver=approver, quote=quote, source=source, timestamp=timestamp)
