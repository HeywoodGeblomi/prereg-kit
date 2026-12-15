"""Append-only local publish log. This does not post or push anything."""

from __future__ import annotations

import fcntl
import json
from pathlib import Path
from typing import Any

from . import hashutil
from .paths import PUBLISHES_DIR, init_store, now_iso

LEDGER_NAME = "PUBLISHES.jsonl"
GENESIS = hashutil.ZERO_HASH


class PublishError(Exception):
    """Raised when a publish record cannot be written or the log does not verify."""


class PublishLog:
    def __init__(self, store: Path | str):
        self.store = init_store(Path(store))
        self.path = self.store / PUBLISHES_DIR / LEDGER_NAME
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def read_all(self) -> list[dict[str, Any]]:
        if not self.path.is_file():
            return []
        entries = []
        for lineno, line in enumerate(self.path.read_text(encoding="utf-8").splitlines(), start=1):
            if not line.strip():
                continue
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise PublishError(f"{self.path}:{lineno}: invalid publish line ({exc})") from exc
        return entries

    def verify(self) -> list[dict[str, Any]]:
        entries = self.read_all()
        prev = GENESIS
        for index, entry in enumerate(entries, start=1):
            if int(entry.get("seq", 0)) != index:
                raise PublishError(f"{self.path}: seq out of order at line {index}")
            if entry.get("prev_hash") != prev:
                raise PublishError(f"{self.path}: chain break at seq {index}")
            if entry.get("entry_hash") != _entry_hash(entry):
                raise PublishError(f"{self.path}: entry_hash mismatch at seq {index}")
            prev = entry["entry_hash"]
        return entries

    def append(
        self,
        *,
        what: str,
        who: str,
        destination: str = "",
        note: str = "",
        approval: dict[str, Any] | None = None,
        timestamp: str | None = None,
    ) -> dict[str, Any]:
        if not what or not str(what).strip():
            raise PublishError("what is required")
        if not who or not str(who).strip():
            raise PublishError("who is required")
        self.path.touch(exist_ok=True)
        with self.path.open("a+", encoding="utf-8") as handle:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            try:
                handle.seek(0)
                existing = []
                raw = handle.read()
                for lineno, line in enumerate(raw.splitlines(), start=1):
                    if line.strip():
                        existing.append(json.loads(line))
                prev = GENESIS
                for index, entry in enumerate(existing, start=1):
                    if int(entry.get("seq", 0)) != index or entry.get("prev_hash") != prev:
                        raise PublishError(f"{self.path}: publish log does not verify")
                    if entry.get("entry_hash") != _entry_hash(entry):
                        raise PublishError(f"{self.path}: entry_hash mismatch at seq {index}")
                    prev = entry["entry_hash"]
                seq = len(existing) + 1
                entry = {
                    "seq": seq,
                    "publish_id": f"P{seq}",
                    "what": str(what),
                    "who": str(who).strip(),
                    "destination": destination or "",
                    "note": note or "",
                    "approval": approval,
                    "timestamp": timestamp or now_iso(),
                    "prev_hash": prev,
                }
                entry["entry_hash"] = _entry_hash(entry)
                handle.write(hashutil.canonical_json(entry) + "\n")
                handle.flush()
                return entry
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _entry_hash(entry: dict[str, Any]) -> str:
    payload = {k: v for k, v in entry.items() if k != "entry_hash"}
    return hashutil.sha256_json(payload)
