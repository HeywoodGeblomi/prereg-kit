"""Append-only, hash-chained try ledger. Separate ledgers (e.g. main vs exploratory) are allowed."""

from __future__ import annotations

import fcntl
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

from . import hashutil
from .freeze import FreezeError, resolve_prereg_hash
from .paths import LEDGERS_DIR, init_store, now_iso

GENESIS = hashutil.ZERO_HASH


class LedgerError(Exception):
    """Raised when a ledger cannot be written or does not verify."""


@dataclass
class TryEntry:
    seq: int
    try_id: str
    ledger: str
    who: str
    recipe_hash: str
    data_hash: str
    prereg_hash: str
    timestamp: str
    note: str
    prev_hash: str
    entry_hash: str
    ambiguity_hash: str | None = None
    approval: dict[str, Any] | None = None
    ran_before_registration: bool = False
    scored: bool = True

    def payload(self) -> dict[str, Any]:
        """Fields that are hashed (everything except entry_hash)."""
        return {
            "ambiguity_hash": self.ambiguity_hash,
            "approval": self.approval,
            "data_hash": self.data_hash,
            "ledger": self.ledger,
            "note": self.note,
            "prev_hash": self.prev_hash,
            "prereg_hash": self.prereg_hash,
            "ran_before_registration": bool(self.ran_before_registration),
            "recipe_hash": self.recipe_hash,
            "scored": bool(self.scored),
            "seq": self.seq,
            "timestamp": self.timestamp,
            "try_id": self.try_id,
            "who": self.who,
        }

    def to_dict(self) -> dict[str, Any]:
        data = self.payload()
        data["entry_hash"] = self.entry_hash
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TryEntry":
        return cls(
            seq=int(data["seq"]),
            try_id=str(data["try_id"]),
            ledger=str(data["ledger"]),
            who=str(data["who"]),
            recipe_hash=hashutil.normalize_hash(data["recipe_hash"]),
            data_hash=hashutil.normalize_hash(data["data_hash"]),
            prereg_hash=hashutil.normalize_hash(data["prereg_hash"]),
            timestamp=str(data["timestamp"]),
            note=str(data.get("note") or ""),
            prev_hash=hashutil.normalize_hash(data["prev_hash"]),
            entry_hash=hashutil.normalize_hash(data["entry_hash"]),
            ambiguity_hash=(
                hashutil.normalize_hash(data["ambiguity_hash"]) if data.get("ambiguity_hash") else None
            ),
            approval=data.get("approval"),
            ran_before_registration=bool(data.get("ran_before_registration", False)),
            scored=bool(data.get("scored", True)),
        )


def compute_entry_hash(payload: dict[str, Any]) -> str:
    return hashutil.sha256_json(payload)


class TryLedger:
    def __init__(self, path: Path | str, *, name: str | None = None):
        self.path = Path(path)
        self.name = name or self.path.stem

    @classmethod
    def in_store(cls, store: Path | str, name: str) -> "TryLedger":
        store_path = init_store(Path(store))
        return cls(store_path / LEDGERS_DIR / f"{name}.jsonl", name=name)

    def exists(self) -> bool:
        return self.path.is_file()

    def __iter__(self) -> Iterator[TryEntry]:
        yield from self.read_all()

    def read_all(self) -> list[TryEntry]:
        if not self.path.is_file():
            return []
        entries: list[TryEntry] = []
        for lineno, line in enumerate(self.path.read_text(encoding="utf-8").splitlines(), start=1):
            if not line.strip():
                continue
            try:
                entries.append(TryEntry.from_dict(json.loads(line)))
            except (json.JSONDecodeError, KeyError, ValueError) as exc:
                raise LedgerError(f"{self.path}:{lineno}: invalid ledger line ({exc})") from exc
        return entries

    def verify(self) -> list[TryEntry]:
        entries = self.read_all()
        prev = GENESIS
        seen_ids: set[str] = set()
        for index, entry in enumerate(entries, start=1):
            if entry.seq != index:
                raise LedgerError(f"{self.path}: seq {entry.seq} is out of order (expected {index})")
            if entry.prev_hash != prev:
                raise LedgerError(
                    f"{self.path}: chain break at {entry.try_id}: prev_hash {entry.prev_hash} != {prev}"
                )
            expected = compute_entry_hash(entry.payload())
            if entry.entry_hash != expected:
                raise LedgerError(
                    f"{self.path}: entry_hash mismatch at {entry.try_id}: "
                    f"{entry.entry_hash} != {expected}"
                )
            if entry.try_id in seen_ids:
                raise LedgerError(f"{self.path}: duplicate try_id {entry.try_id}")
            if entry.ledger != self.name:
                raise LedgerError(
                    f"{self.path}: entry {entry.try_id} has ledger {entry.ledger!r}, expected {self.name!r}"
                )
            seen_ids.add(entry.try_id)
            prev = entry.entry_hash
        return entries

    def next_try_id(self, prefix: str | None = None) -> str:
        entries = self.read_all()
        prefix = prefix if prefix is not None else _default_prefix(self.name)
        n = len(entries) + 1
        return f"{prefix}{n}"

    def append(
        self,
        *,
        who: str,
        recipe_hash: str,
        data_hash: str,
        prereg_hash: str | None = None,
        prereg: Path | str | None = None,
        store: Path | str | None = None,
        note: str = "",
        try_id: str | None = None,
        timestamp: str | None = None,
        id_prefix: str | None = None,
        ambiguity_hash: str | None = None,
        approval: dict[str, Any] | None = None,
        scored: bool = True,
        after_the_fact: bool = False,
    ) -> TryEntry:
        """Append one try. The prereg must verify (folder) and/or be registered in the store.

        A scored try (the default) is refused unless the recipe hash *and* the
        ambiguity hash were registered on the store earlier than this timestamp.
        After-the-fact logs (``after_the_fact=True`` / ``scored=False``) are
        still written, but carry ``ran_before_registration`` when that order
        was not met.
        """
        if not who or not str(who).strip():
            raise LedgerError("who is required")
        if prereg is None and store is None:
            raise LedgerError(
                "a try must reference a frozen prereg: pass a --prereg folder and/or "
                "a --store where that prereg hash is registered"
            )
        try:
            resolved = resolve_prereg_hash(
                prereg=prereg, prereg_hash=prereg_hash, store=store, verify=True
            )
        except FreezeError as exc:
            raise LedgerError(str(exc)) from exc
        scored_flag = bool(scored) and not after_the_fact
        when = timestamp or now_iso()
        recipe_digest = hashutil.normalize_hash(recipe_hash)
        ambi_digest = hashutil.normalize_hash(ambiguity_hash) if ambiguity_hash else None
        ran_before = True
        if store is not None and ambi_digest is not None:
            from .recipes import RecipeError, RecipeRegistry

            registry = RecipeRegistry(store)
            ran_before = not (
                registry.was_registered_before(recipe_digest, when, kind="recipe")
                and registry.was_registered_before(ambi_digest, when, kind="ambiguity")
            )
            if scored_flag and ran_before:
                try:
                    registry.require_registered_before(
                        recipe_hash=recipe_digest, ambiguity_hash=ambi_digest, when=when
                    )
                except RecipeError as exc:
                    raise LedgerError(str(exc)) from exc
        elif scored_flag:
            raise LedgerError(
                "a scored try requires a --store and both a recipe hash and an "
                "ambiguity hash registered earlier; use after_the_fact=True to "
                "log a late try with ran_before_registration"
            )
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.touch(exist_ok=True)
        with self.path.open("a+", encoding="utf-8") as handle:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            try:
                handle.seek(0)
                raw = handle.read()
                existing = _parse_lines(raw, self.path)
                _verify_entries(existing, self.path, self.name)
                seq = len(existing) + 1
                tid = try_id or f"{(id_prefix if id_prefix is not None else _default_prefix(self.name))}{seq}"
                if any(entry.try_id == tid for entry in existing):
                    raise LedgerError(f"try_id already present: {tid}")
                prev = existing[-1].entry_hash if existing else GENESIS
                entry = TryEntry(
                    seq=seq,
                    try_id=tid,
                    ledger=self.name,
                    who=str(who).strip(),
                    recipe_hash=recipe_digest,
                    data_hash=hashutil.normalize_hash(data_hash),
                    prereg_hash=resolved,
                    timestamp=when,
                    note=note or "",
                    prev_hash=prev,
                    entry_hash="",  # filled next
                    ambiguity_hash=ambi_digest,
                    approval=approval,
                    ran_before_registration=bool(ran_before),
                    scored=scored_flag,
                )
                entry.entry_hash = compute_entry_hash(entry.payload())
                handle.write(hashutil.canonical_json(entry.to_dict()) + "\n")
                handle.flush()
                return entry
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _default_prefix(name: str) -> str:
    lowered = name.lower()
    if lowered.startswith("explor"):
        return "E"
    if lowered in {"main", "primary"}:
        return "T"
    return "T"


def _parse_lines(raw: str, path: Path) -> list[TryEntry]:
    entries: list[TryEntry] = []
    for lineno, line in enumerate(raw.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            entries.append(TryEntry.from_dict(json.loads(line)))
        except (json.JSONDecodeError, KeyError, ValueError) as exc:
            raise LedgerError(f"{path}:{lineno}: invalid ledger line ({exc})") from exc
    return entries


def _verify_entries(entries: list[TryEntry], path: Path, name: str) -> None:
    prev = GENESIS
    seen: set[str] = set()
    for index, entry in enumerate(entries, start=1):
        if entry.seq != index:
            raise LedgerError(f"{path}: seq {entry.seq} is out of order (expected {index})")
        if entry.prev_hash != prev:
            raise LedgerError(f"{path}: chain break at {entry.try_id}")
        if entry.entry_hash != compute_entry_hash(entry.payload()):
            raise LedgerError(f"{path}: entry_hash mismatch at {entry.try_id}")
        if entry.try_id in seen:
            raise LedgerError(f"{path}: duplicate try_id {entry.try_id}")
        if entry.ledger != name:
            raise LedgerError(f"{path}: entry {entry.try_id} has ledger {entry.ledger!r}, expected {name!r}")
        seen.add(entry.try_id)
        prev = entry.entry_hash
