"""Blind escrow: commit a results-table hash first, reveal only after every harness has committed."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import hashutil
from .paths import ESCROW_DIR, init_store, now_iso, write_json

SESSION_NAME = "SESSION.json"
COMMITS_DIR = "commits"
REVEALS_DIR = "reveals"


class EscrowError(Exception):
    """Raised when an escrow session cannot be written or a reveal is premature."""


@dataclass
class EscrowStatus:
    session: str
    prereg_hash: str | None
    expected: list[str]
    committed: dict[str, dict[str, Any]]
    revealed: list[str]

    @property
    def all_committed(self) -> bool:
        return all(name in self.committed for name in self.expected)

    def as_dict(self) -> dict[str, Any]:
        return {
            "session": self.session,
            "prereg_hash": self.prereg_hash,
            "expected": self.expected,
            "committed": sorted(self.committed),
            "revealed": self.revealed,
            "all_committed": self.all_committed,
            "commits": self.committed,
        }


class Escrow:
    def __init__(self, path: Path | str):
        self.path = Path(path).resolve()

    @classmethod
    def in_store(cls, store: Path | str, session: str) -> "Escrow":
        _check_name(session)
        root = init_store(Path(store)) / ESCROW_DIR / session
        return cls(root)

    def init(self, harnesses: list[str], *, prereg_hash: str | None = None, session: str | None = None) -> EscrowStatus:
        names = [_check_name(h) for h in harnesses]
        if len(names) != len(set(names)):
            raise EscrowError("harness names must be unique")
        if len(names) < 1:
            raise EscrowError("at least one harness is required")
        if self.path.exists() and (self.path / SESSION_NAME).is_file():
            raise EscrowError(f"escrow session already exists: {self.path}")
        self.path.mkdir(parents=True, exist_ok=True)
        (self.path / COMMITS_DIR).mkdir(exist_ok=True)
        (self.path / REVEALS_DIR).mkdir(exist_ok=True)
        record = {
            "session": session or self.path.name,
            "harnesses": names,
            "prereg_hash": hashutil.normalize_hash(prereg_hash) if prereg_hash else None,
            "created": now_iso(),
        }
        write_json(self.path / SESSION_NAME, record, readonly=True)
        return self.status()

    def _session(self) -> dict[str, Any]:
        path = self.path / SESSION_NAME
        if not path.is_file():
            raise EscrowError(f"no escrow session at {self.path}")
        return json.loads(path.read_text(encoding="utf-8"))

    def status(self) -> EscrowStatus:
        record = self._session()
        committed: dict[str, dict[str, Any]] = {}
        for path in sorted((self.path / COMMITS_DIR).glob("*.json")):
            committed[path.stem] = json.loads(path.read_text(encoding="utf-8"))
        revealed = sorted(p.name for p in (self.path / REVEALS_DIR).iterdir() if p.is_dir() or p.is_file())
        return EscrowStatus(
            session=record["session"],
            prereg_hash=record.get("prereg_hash"),
            expected=list(record["harnesses"]),
            committed=committed,
            revealed=revealed,
        )

    def commit(
        self,
        harness: str,
        table: Path | str,
        *,
        who: str = "",
        blind: bool = True,
        reason: str = "",
    ) -> dict[str, Any]:
        record = self._session()
        name = _check_name(harness)
        if name not in record["harnesses"]:
            raise EscrowError(f"{name!r} is not an expected harness: {record['harnesses']}")
        dest = self.path / COMMITS_DIR / f"{name}.json"
        table_path = Path(table).resolve()
        if not table_path.is_file():
            raise EscrowError(f"results table is not a file: {table_path}")
        digest = hashutil.sha256_file(table_path)
        if not blind and not str(reason).strip():
            raise EscrowError(
                "a non-blind submission requires a reason "
                "(e.g. \"saw another harness's results before locking\")"
            )
        if dest.exists():
            existing = json.loads(dest.read_text(encoding="utf-8"))
            same = (
                existing.get("table_hash") == digest
                and bool(existing.get("blind", True)) == bool(blind)
                and existing.get("reason", "") == (reason or "")
            )
            if same:
                return existing  # idempotent same-hash recommit
            raise EscrowError(
                f"{name!r} already committed hash {existing['table_hash']}; "
                f"refusing a different hash {digest}"
            )
        payload = {
            "harness": name,
            "table_hash": digest,
            "table_name": table_path.name,
            "timestamp": now_iso(),
            "who": who or name,
            "blind": bool(blind),
            "reason": reason or "",
        }
        write_json(dest, payload, readonly=True)
        return payload

    def reveal(self, harness: str, table: Path | str, *, who: str = "") -> dict[str, Any]:
        status = self.status()
        name = _check_name(harness)
        if name not in status.expected:
            raise EscrowError(f"{name!r} is not an expected harness: {status.expected}")
        if not status.all_committed:
            missing = [h for h in status.expected if h not in status.committed]
            raise EscrowError(
                "refuse reveal: not every expected harness has committed "
                f"(waiting on: {', '.join(missing)})"
            )
        table_path = Path(table).resolve()
        if not table_path.is_file():
            raise EscrowError(f"results table is not a file: {table_path}")
        digest = hashutil.sha256_file(table_path)
        committed = status.committed[name]["table_hash"]
        if digest != committed:
            raise EscrowError(
                f"reveal hash for {name!r} is {digest}, which does not match "
                f"the committed hash {committed}"
            )
        dest_dir = self.path / REVEALS_DIR / name
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / table_path.name
        if dest.exists():
            if hashutil.sha256_file(dest) == digest:
                return {"harness": name, "table_hash": digest, "path": str(dest), "idempotent": True}
            raise EscrowError(f"a different reveal already exists for {name!r}")
        dest.write_bytes(table_path.read_bytes())
        meta = {
            "harness": name,
            "table_hash": digest,
            "path": str(dest),
            "timestamp": now_iso(),
            "who": who or name,
        }
        write_json(dest_dir / "REVEAL.json", meta, readonly=True)
        return meta

    def blindness(self) -> dict[str, dict[str, Any]]:
        """Per-harness blind flags from commits, for ``diff_tables(..., blindness=...)``."""
        status = self.status()
        out: dict[str, dict[str, Any]] = {}
        for name, commit in status.committed.items():
            out[name] = {"blind": bool(commit.get("blind", True)), "reason": commit.get("reason") or ""}
        return out


def _check_name(name: str) -> str:
    text = str(name).strip()
    if not text or not all(ch.isalnum() or ch in "-_" for ch in text):
        raise EscrowError(f"invalid harness or session name: {name!r}")
    return text
