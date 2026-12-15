"""Append-only, versioned errata. Corrections never edit or delete the original."""

from __future__ import annotations

import fcntl
import json
from pathlib import Path
from typing import Any

from . import hashutil
from .freeze import FreezeError, verify_dir
from .ledger import LedgerError, TryLedger
from .paths import ERRATA_DIR, init_store, now_iso

# Manifest name lives in freeze; avoid a circular import name if needed.
from .freeze import MANIFEST_NAME

LEDGER_NAME = "ERRATA.jsonl"
GENESIS = hashutil.ZERO_HASH


class ErratumError(Exception):
    """Raised when an erratum cannot be recorded or an original has changed."""


class ErrataLog:
    def __init__(self, store: Path | str):
        self.store = init_store(Path(store))
        self.path = self.store / ERRATA_DIR / LEDGER_NAME
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def read_all(self) -> list[dict[str, Any]]:
        if not self.path.is_file():
            return []
        entries: list[dict[str, Any]] = []
        for lineno, line in enumerate(self.path.read_text(encoding="utf-8").splitlines(), start=1):
            if not line.strip():
                continue
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise ErratumError(f"{self.path}:{lineno}: invalid erratum line ({exc})") from exc
        return entries

    def verify_chain(self) -> list[dict[str, Any]]:
        entries = self.read_all()
        _verify_chain(entries, self.path)
        return entries

    def add(
        self,
        *,
        text: str,
        ref: str,
        ref_type: str | None = None,
        prereg: Path | str | None = None,
        ledger: str | Path | None = None,
        who: str = "",
        approval: dict[str, Any] | None = None,
        timestamp: str | None = None,
    ) -> dict[str, Any]:
        """Append a new versioned erratum that points at an unchanged original.

        ``ref`` is a try id, a ledger entry hash, or a frozen prereg hash.
        The original is snapshotted (hash + path) and is never edited.
        """
        if not text or not str(text).strip():
            raise ErratumError("erratum text is required")
        original = _resolve_original(
            self.store, ref=ref, ref_type=ref_type, prereg=prereg, ledger=ledger
        )
        self.path.touch(exist_ok=True)
        with self.path.open("a+", encoding="utf-8") as handle:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            try:
                handle.seek(0)
                existing = _parse(handle.read(), self.path)
                _verify_chain(existing, self.path)
                version = 1 + sum(1 for e in existing if e.get("ref") == original["ref"] and e.get("ref_type") == original["ref_type"])
                seq = len(existing) + 1
                entry = {
                    "seq": seq,
                    "erratum_id": f"ERR-{seq}",
                    "version": version,
                    "ref": original["ref"],
                    "ref_type": original["ref_type"],
                    "original_hash": original["original_hash"],
                    "original_path": original.get("original_path"),
                    "ledger": original.get("ledger"),
                    "try_id": original.get("try_id"),
                    "text": str(text),
                    "who": (who or "").strip(),
                    "approval": approval,
                    "timestamp": timestamp or now_iso(),
                    "prev_hash": existing[-1]["entry_hash"] if existing else GENESIS,
                }
                entry["entry_hash"] = _entry_hash(entry)
                handle.write(hashutil.canonical_json(entry) + "\n")
                handle.flush()
                return entry
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

    def verify(self) -> dict[str, Any]:
        """Re-check the errata chain and that every referenced original is unchanged.

        Fails if an old erratum line was edited or if a referenced ledger entry
        or frozen folder no longer matches the snapshotted hash.
        """
        entries = self.verify_chain()
        problems: list[str] = []
        for entry in entries:
            try:
                current = _current_original_hash(self.store, entry)
            except ErratumError as exc:
                problems.append(str(exc))
                continue
            if current != entry["original_hash"]:
                problems.append(
                    f"{entry['erratum_id']}: original {entry['ref_type']} {entry['ref']} "
                    f"has changed ({current} != {entry['original_hash']})"
                )
        if problems:
            raise ErratumError("erratum verification failed:\n  " + "\n  ".join(problems))
        return {"ok": True, "n": len(entries), "path": str(self.path), "errata": entries}


def _entry_hash(entry: dict[str, Any]) -> str:
    payload = {k: v for k, v in entry.items() if k != "entry_hash"}
    return hashutil.sha256_json(payload)


def _parse(raw: str, path: Path) -> list[dict[str, Any]]:
    entries = []
    for lineno, line in enumerate(raw.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            entries.append(json.loads(line))
        except json.JSONDecodeError as exc:
            raise ErratumError(f"{path}:{lineno}: invalid erratum line ({exc})") from exc
    return entries


def _verify_chain(entries: list[dict[str, Any]], path: Path) -> None:
    prev = GENESIS
    seen: set[str] = set()
    for index, entry in enumerate(entries, start=1):
        if int(entry.get("seq", 0)) != index:
            raise ErratumError(f"{path}: seq {entry.get('seq')} is out of order (expected {index})")
        if entry.get("prev_hash") != prev:
            raise ErratumError(f"{path}: chain break at {entry.get('erratum_id')}")
        if entry.get("entry_hash") != _entry_hash(entry):
            raise ErratumError(f"{path}: entry_hash mismatch at {entry.get('erratum_id')} (an old erratum was changed)")
        eid = entry.get("erratum_id")
        if eid in seen:
            raise ErratumError(f"{path}: duplicate erratum_id {eid}")
        seen.add(eid)
        prev = entry["entry_hash"]


def _resolve_original(
    store: Path,
    *,
    ref: str,
    ref_type: str | None,
    prereg: Path | str | None,
    ledger: str | Path | None,
) -> dict[str, Any]:
    kind = (ref_type or "").strip().lower() or None
    if kind in {None, "freeze", "prereg", "folder"} or prereg is not None:
        if prereg is not None:
            try:
                result = verify_dir(prereg)
            except FreezeError as exc:
                raise ErratumError(str(exc)) from exc
            digest = result.prereg_hash
            if hashutil.is_sha256(ref) and hashutil.normalize_hash(ref) != digest:
                raise ErratumError(f"ref {ref} does not match verified folder hash {digest}")
            return {
                "ref_type": "freeze",
                "ref": digest,
                "original_hash": digest,
                "original_path": str(Path(prereg).resolve()),
                "ledger": None,
                "try_id": None,
            }
        if kind in {"freeze", "prereg", "folder"} or (kind is None and hashutil.is_sha256(ref)):
            # Prefer a freeze match when the hash is registered or looks like a prereg hash
            # and no ledger hint was given.
            if kind in {"freeze", "prereg", "folder"} or ledger is None:
                found = _lookup_freeze(store, ref)
                if found is not None:
                    return found
                if kind in {"freeze", "prereg", "folder"}:
                    raise ErratumError(f"frozen prereg not found for ref {ref}")
    if kind in {None, "ledger", "try"} or ledger is not None:
        found = _lookup_ledger(store, ref, ledger=ledger)
        if found is not None:
            return found
        if kind in {"ledger", "try"}:
            raise ErratumError(f"ledger entry not found for ref {ref}")
    raise ErratumError(f"could not resolve original for ref {ref!r}; pass --ref-type and --prereg or --ledger")


def _lookup_freeze(store: Path, ref: str) -> dict[str, Any] | None:
    if not hashutil.is_sha256(ref):
        return None
    digest = hashutil.normalize_hash(ref)
    registered = store / "freezes" / f"{digest}.json"
    if registered.is_file():
        data = json.loads(registered.read_text(encoding="utf-8"))
        folder = data.get("folder")
        if folder and Path(folder).is_dir() and (Path(folder) / MANIFEST_NAME).is_file():
            try:
                current = verify_dir(folder).prereg_hash
            except FreezeError as exc:
                raise ErratumError(str(exc)) from exc
            if current != digest:
                raise ErratumError(f"registered freeze {digest} no longer matches folder {folder}")
        return {
            "ref_type": "freeze",
            "ref": digest,
            "original_hash": digest,
            "original_path": data.get("folder") or data.get("manifest_path"),
            "ledger": None,
            "try_id": None,
        }
    return None


def _lookup_ledger(store: Path, ref: str, *, ledger: str | Path | None) -> dict[str, Any] | None:
    candidates: list[TryLedger] = []
    if ledger is not None:
        path = Path(str(ledger))
        if path.is_file() or str(ledger).endswith(".jsonl"):
            candidates.append(TryLedger(path, name=path.stem))
        else:
            candidates.append(TryLedger.in_store(store, str(ledger)))
    else:
        ledgers_dir = store / "ledgers"
        if ledgers_dir.is_dir():
            for path in sorted(ledgers_dir.glob("*.jsonl")):
                candidates.append(TryLedger(path, name=path.stem))
    for item in candidates:
        try:
            entries = item.verify()
        except LedgerError as exc:
            raise ErratumError(str(exc)) from exc
        for entry in entries:
            if entry.try_id == ref or entry.entry_hash == (hashutil.normalize_hash(ref) if hashutil.is_sha256(ref) else ref):
                return {
                    "ref_type": "ledger",
                    "ref": entry.try_id,
                    "original_hash": entry.entry_hash,
                    "original_path": str(item.path),
                    "ledger": item.name,
                    "try_id": entry.try_id,
                }
    return None


def _current_original_hash(store: Path, entry: dict[str, Any]) -> str:
    if entry["ref_type"] == "freeze":
        path = entry.get("original_path")
        if path and Path(path).is_dir() and (Path(path) / MANIFEST_NAME).is_file():
            try:
                return verify_dir(path).prereg_hash
            except FreezeError as exc:
                raise ErratumError(f"{entry.get('erratum_id')}: {exc}") from exc
        if path and Path(path).is_file():
            return hashutil.sha256_file(Path(path))
        # Fall back to the registered freeze record existing unchanged.
        registered = store / "freezes" / f"{entry['original_hash']}.json"
        if registered.is_file():
            return entry["original_hash"]
        raise ErratumError(f"{entry.get('erratum_id')}: original freeze {entry['ref']} is no longer available to verify")
    if entry["ref_type"] == "ledger":
        path = entry.get("original_path")
        name = entry.get("ledger")
        if path and Path(path).is_file():
            item = TryLedger(path, name=name or Path(path).stem)
        elif name:
            item = TryLedger.in_store(store, name)
        else:
            raise ErratumError(f"{entry.get('erratum_id')}: no ledger path to re-check")
        try:
            entries = item.verify()
        except LedgerError as exc:
            raise ErratumError(f"{entry.get('erratum_id')}: {exc}") from exc
        for found in entries:
            if found.try_id == entry.get("try_id") or found.try_id == entry.get("ref"):
                return found.entry_hash
        raise ErratumError(f"{entry.get('erratum_id')}: ledger entry {entry.get('try_id') or entry['ref']} is missing")
    raise ErratumError(f"{entry.get('erratum_id')}: unknown ref_type {entry.get('ref_type')}")
