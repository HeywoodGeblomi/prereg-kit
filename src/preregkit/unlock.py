"""Gate sealed data sets behind a frozen prereg hash. One-shot holdouts open once."""

from __future__ import annotations

import json
import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import hashutil
from .freeze import FreezeError, resolve_prereg_hash
from .paths import SEALS_DIR, init_store, make_readonly, now_iso, write_json

SEAL_NAME = "SEAL.json"
OPENINGS_NAME = "OPENINGS.jsonl"
PAYLOAD_DIR = "payload"
POINTER_NAME = "SOURCE.txt"


class UnlockError(Exception):
    """Raised when a seal cannot be created or a dataset cannot be opened."""


@dataclass
class SealInfo:
    name: str
    one_shot: bool
    prereg_hash: str
    data_hash: str
    sealed: str
    source: str
    payload_dir: str
    openings: list[dict[str, Any]]

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "one_shot": self.one_shot,
            "prereg_hash": self.prereg_hash,
            "data_hash": self.data_hash,
            "sealed": self.sealed,
            "source": self.source,
            "payload_dir": self.payload_dir,
            "n_openings": len(self.openings),
            "openings": self.openings,
            "opened": bool(self.openings),
        }


class SealStore:
    def __init__(self, store: Path | str):
        self.store = init_store(Path(store))
        self.root = self.store / SEALS_DIR
        self.root.mkdir(parents=True, exist_ok=True)

    def _dir(self, name: str) -> Path:
        _check_name(name)
        return self.root / name

    def seal(
        self,
        name: str,
        data: Path | str,
        *,
        prereg_hash: str | None = None,
        prereg: Path | str | None = None,
        one_shot: bool = False,
    ) -> SealInfo:
        """Copy ``data`` behind a seal bound to a frozen prereg hash."""
        if prereg is None and prereg_hash is None:
            raise UnlockError("seal requires --prereg and/or --prereg-hash")
        try:
            if prereg is not None:
                required = resolve_prereg_hash(
                    prereg=prereg, prereg_hash=prereg_hash, store=None, verify=True
                )
            else:
                # A bare hash may be one already registered in this store.
                try:
                    required = resolve_prereg_hash(
                        prereg=None, prereg_hash=prereg_hash, store=self.store, verify=False
                    )
                except FreezeError:
                    required = hashutil.normalize_hash(prereg_hash)  # type: ignore[arg-type]
        except FreezeError as exc:
            raise UnlockError(str(exc)) from exc

        src = Path(data).resolve()
        if not src.exists():
            raise UnlockError(f"data path does not exist: {src}")
        dest_dir = self._dir(name)
        if dest_dir.exists():
            raise UnlockError(f"seal already exists: {name}")
        payload = dest_dir / PAYLOAD_DIR
        payload.mkdir(parents=True)
        if src.is_dir():
            shutil.copytree(src, payload, dirs_exist_ok=True, symlinks=False)
        elif src.is_file():
            shutil.copy2(src, payload / src.name)
        else:
            raise UnlockError(f"cannot seal special file: {src}")
        data_hash = _hash_tree(payload)
        make_readonly(payload)
        record = {
            "name": name,
            "one_shot": bool(one_shot),
            "prereg_hash": required,
            "data_hash": data_hash,
            "sealed": now_iso(),
            "source": str(src),
            "payload_dir": str(payload),
        }
        write_json(dest_dir / SEAL_NAME, record, readonly=True)
        (dest_dir / OPENINGS_NAME).touch()
        (dest_dir / POINTER_NAME).write_text(str(src) + "\n", encoding="utf-8")
        return self.status(name)

    def status(self, name: str | None = None) -> SealInfo | list[SealInfo]:
        if name is None:
            names = sorted(p.name for p in self.root.iterdir() if p.is_dir() and (p / SEAL_NAME).is_file())
            return [self.status(n) for n in names]  # type: ignore[return-value]
        dest = self._dir(name)
        record = json.loads((dest / SEAL_NAME).read_text(encoding="utf-8"))
        openings = _read_openings(dest / OPENINGS_NAME)
        return SealInfo(
            name=record["name"],
            one_shot=bool(record["one_shot"]),
            prereg_hash=record["prereg_hash"],
            data_hash=record["data_hash"],
            sealed=record["sealed"],
            source=record["source"],
            payload_dir=record["payload_dir"],
            openings=openings,
        )

    def open(
        self,
        name: str,
        *,
        prereg_hash: str | None = None,
        prereg: Path | str | None = None,
        dest: Path | str | None = None,
        who: str = "",
    ) -> Path:
        """Open a sealed set. Scoring code must present the bound frozen prereg hash.

        A one-shot holdout records this opening and refuses a second call.
        Returns the payload directory, or ``dest`` if a copy was requested.
        """
        info = self.status(name)
        if prereg is not None:
            try:
                presented = resolve_prereg_hash(
                    prereg=prereg, prereg_hash=prereg_hash, store=None, verify=True
                )
            except FreezeError as exc:
                raise UnlockError(str(exc)) from exc
        elif prereg_hash:
            presented = hashutil.normalize_hash(prereg_hash)
        else:
            raise UnlockError("open requires --prereg and/or --prereg-hash")
        if presented != info.prereg_hash:
            raise UnlockError(
                f"sealed set {name!r} is bound to prereg {info.prereg_hash}; "
                f"presented {presented}"
            )
        if info.one_shot and info.openings:
            first = info.openings[0]
            raise UnlockError(
                f"one-shot set {name!r} was already opened at {first.get('timestamp')} "
                f"and will not be opened again"
            )
        opening = {
            "name": name,
            "prereg_hash": presented,
            "timestamp": now_iso(),
            "who": who or "",
            "dest": str(Path(dest).resolve()) if dest else None,
        }
        openings_path = self._dir(name) / OPENINGS_NAME
        with openings_path.open("a", encoding="utf-8") as handle:
            handle.write(hashutil.canonical_json(opening) + "\n")
        payload = Path(info.payload_dir)
        # Confirm the payload still matches the seal hash.
        current = _hash_tree(payload)
        if current != info.data_hash:
            raise UnlockError(f"payload hash has changed for {name!r}: {current} != {info.data_hash}")
        if dest is not None:
            dest_path = Path(dest).resolve()
            if dest_path.is_file():
                raise UnlockError(f"destination already exists: {dest_path}")
            if dest_path.is_dir() and any(dest_path.iterdir()):
                raise UnlockError(f"destination already exists: {dest_path}")
            if dest_path.is_dir():
                dest_path.rmdir()
            shutil.copytree(payload, dest_path)
            return dest_path
        return payload


def _check_name(name: str) -> None:
    if not name or not all(ch.isalnum() or ch in "-_" for ch in name) or name in {".", ".."}:
        raise UnlockError(f"invalid seal name: {name!r}")


def _read_openings(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            out.append(json.loads(line))
    return out


def _hash_tree(root: Path) -> str:
    """Stable hash of a copied payload tree (paths + file digests)."""
    entries: list[tuple[str, str]] = []
    root = root.resolve()
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames.sort()
        base = Path(dirpath)
        for name in sorted(filenames):
            path = base / name
            if path.is_symlink():
                raise UnlockError(f"symlink in sealed payload: {path}")
            rel = "./" + path.relative_to(root).as_posix()
            entries.append((hashutil.sha256_file(path), rel))
    # Include empty directories so a empty-file tree still has a defined hash if needed.
    text = "".join(f"{digest}  {rel}\n" for digest, rel in entries)
    return hashutil.sha256_text(text)
