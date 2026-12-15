"""Recipe registry: a recipe hash must be registered before a try is logged as scored."""

from __future__ import annotations

import fcntl
import json
from pathlib import Path
from typing import Any

from . import hashutil
from .paths import RECIPES_DIR, init_store, now_iso, parse_iso

LEDGER_NAME = "RECIPES.jsonl"
GENESIS = hashutil.ZERO_HASH


class RecipeError(Exception):
    """Raised when a recipe cannot be registered or the registry is corrupt."""


class RecipeRegistry:
    def __init__(self, store: Path | str):
        self.store = init_store(Path(store))
        self.path = self.store / RECIPES_DIR / LEDGER_NAME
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
                raise RecipeError(f"{self.path}:{lineno}: invalid registry line ({exc})") from exc
        return entries

    def verify(self) -> list[dict[str, Any]]:
        entries = self.read_all()
        prev = GENESIS
        for index, entry in enumerate(entries, start=1):
            if int(entry.get("seq", 0)) != index:
                raise RecipeError(f"{self.path}: seq out of order at line {index}")
            if entry.get("prev_hash") != prev:
                raise RecipeError(f"{self.path}: chain break at seq {index}")
            expected = _entry_hash(entry)
            if entry.get("entry_hash") != expected:
                raise RecipeError(f"{self.path}: entry_hash mismatch at seq {index}")
            prev = entry["entry_hash"]
        return entries

    def register(
        self,
        recipe_hash: str,
        *,
        who: str,
        note: str = "",
        timestamp: str | None = None,
        kind: str = "recipe",
    ) -> dict[str, Any]:
        if not who or not str(who).strip():
            raise RecipeError("who is required")
        kind = _check_kind(kind)
        digest = hashutil.normalize_hash(recipe_hash)
        self.path.touch(exist_ok=True)
        with self.path.open("a+", encoding="utf-8") as handle:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            try:
                handle.seek(0)
                existing = self._parse(handle.read())
                self._verify(existing)
                seq = len(existing) + 1
                entry = {
                    "seq": seq,
                    "kind": kind,
                    "recipe_hash": digest,
                    "who": str(who).strip(),
                    "note": note or "",
                    "timestamp": timestamp or now_iso(),
                    "prev_hash": existing[-1]["entry_hash"] if existing else GENESIS,
                }
                entry["entry_hash"] = _entry_hash(entry)
                handle.write(hashutil.canonical_json(entry) + "\n")
                handle.flush()
                return entry
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

    def register_ambiguity(self, ambiguity_hash: str, **kwargs: Any) -> dict[str, Any]:
        return self.register(ambiguity_hash, kind="ambiguity", **kwargs)

    def earliest(self, recipe_hash: str, *, kind: str | None = None) -> dict[str, Any] | None:
        digest = hashutil.normalize_hash(recipe_hash)
        matches = [
            e
            for e in self.read_all()
            if e.get("recipe_hash") == digest and (kind is None or e.get("kind", "recipe") == kind)
        ]
        if not matches:
            return None
        return min(matches, key=lambda e: parse_iso(e["timestamp"]))

    def was_registered_before(self, recipe_hash: str, when: str, *, kind: str | None = None) -> bool:
        first = self.earliest(recipe_hash, kind=kind)
        if first is None:
            return False
        return parse_iso(first["timestamp"]) < parse_iso(when)

    def require_registered_before(
        self,
        *,
        recipe_hash: str,
        ambiguity_hash: str,
        when: str,
    ) -> None:
        if not self.was_registered_before(recipe_hash, when, kind="recipe"):
            raise RecipeError(
                "recipe hash was not registered before this timestamp; "
                "register the recipe (and ambiguity) hashes before scoring"
            )
        if not self.was_registered_before(ambiguity_hash, when, kind="ambiguity"):
            raise RecipeError(
                "ambiguity hash was not registered before this timestamp; "
                "register the recipe (and ambiguity) hashes before scoring"
            )

    def _parse(self, raw: str) -> list[dict[str, Any]]:
        entries = []
        for lineno, line in enumerate(raw.splitlines(), start=1):
            if not line.strip():
                continue
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise RecipeError(f"{self.path}:{lineno}: invalid registry line ({exc})") from exc
        return entries

    def _verify(self, entries: list[dict[str, Any]]) -> None:
        prev = GENESIS
        for index, entry in enumerate(entries, start=1):
            if int(entry.get("seq", 0)) != index:
                raise RecipeError(f"{self.path}: seq out of order at line {index}")
            if entry.get("prev_hash") != prev:
                raise RecipeError(f"{self.path}: chain break at seq {index}")
            if entry.get("entry_hash") != _entry_hash(entry):
                raise RecipeError(f"{self.path}: entry_hash mismatch at seq {index}")
            prev = entry["entry_hash"]


def _entry_hash(entry: dict[str, Any]) -> str:
    payload = {k: v for k, v in entry.items() if k != "entry_hash"}
    return hashutil.sha256_json(payload)




def _check_kind(kind: str) -> str:
    text = str(kind).strip().lower()
    if text not in {"recipe", "ambiguity"}:
        raise RecipeError(f"kind must be 'recipe' or 'ambiguity', not {kind!r}")
    return text
