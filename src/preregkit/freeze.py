"""Hash a prereg folder into a FROZEN.sha256 manifest and re-check it later."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from . import hashutil
from .paths import FREEZES_DIR, init_store, make_readonly, now_iso, write_json

MANIFEST_NAME = "FROZEN.sha256"
# Never include the manifest itself, or a leftover root-hash sidecar, in the tree hash.
SKIP_NAMES = {MANIFEST_NAME, "FROZEN.ROOT"}


class FreezeError(Exception):
    """Raised when a folder cannot be frozen or a manifest does not verify."""


@dataclass
class FreezeResult:
    folder: Path
    manifest_path: Path
    prereg_hash: str
    files: list[tuple[str, str]] = field(default_factory=list)
    readonly: bool = False

    def as_dict(self) -> dict:
        return {
            "folder": str(self.folder),
            "manifest_path": str(self.manifest_path),
            "prereg_hash": self.prereg_hash,
            "n_files": len(self.files),
            "files": [{"sha256": digest, "path": rel} for digest, rel in self.files],
            "readonly": self.readonly,
        }


def iter_prereg_files(folder: Path) -> list[Path]:
    folder = folder.resolve()
    if not folder.is_dir():
        raise FreezeError(f"not a directory: {folder}")
    found: list[Path] = []
    for root, dirs, files in os.walk(folder, followlinks=False):
        dirs[:] = sorted(d for d in dirs if not (Path(root) / d).is_symlink())
        root_path = Path(root)
        for name in sorted(files):
            if name in SKIP_NAMES and root_path.resolve() == folder:
                continue
            path = root_path / name
            if path.is_symlink():
                raise FreezeError(f"refusing to freeze symlink: {path}")
            if not path.is_file():
                continue
            found.append(path)
    if not found:
        raise FreezeError(f"no files to freeze in {folder}")
    return found


def _relpath(folder: Path, path: Path) -> str:
    rel = path.resolve().relative_to(folder.resolve()).as_posix()
    return "./" + rel


def build_manifest_text(files: list[tuple[str, str]]) -> str:
    lines = [f"{digest}  {rel}" for digest, rel in sorted(files, key=lambda item: item[1])]
    return "\n".join(lines) + "\n"


def parse_manifest_text(text: str) -> list[tuple[str, str]]:
    entries: list[tuple[str, str]] = []
    for lineno, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 1)
        if len(parts) != 2:
            raise FreezeError(f"malformed manifest line {lineno}: {raw!r}")
        digest, rel = parts
        digest = hashutil.normalize_hash(digest)
        rel = rel.strip()
        if not rel.startswith("./"):
            rel = "./" + rel.lstrip("/")
        entries.append((digest, rel))
    return entries


def collect_file_hashes(folder: Path) -> list[tuple[str, str]]:
    entries = []
    for path in iter_prereg_files(folder):
        entries.append((hashutil.sha256_file(path), _relpath(folder, path)))
    return sorted(entries, key=lambda item: item[1])


def prereg_hash_of_manifest(manifest_path: Path) -> str:
    return hashutil.sha256_file(manifest_path)


def freeze_dir(
    folder: Path | str,
    *,
    readonly: bool = True,
    register: Path | str | None = None,
) -> FreezeResult:
    """Hash every file in ``folder``, write FROZEN.sha256, optionally make the tree read-only.

    The prereg hash is SHA-256 of the manifest file itself (sha256sum of FROZEN.sha256).
    """
    folder = Path(folder).resolve()
    files = collect_file_hashes(folder)
    text = build_manifest_text(files)
    manifest_path = folder / MANIFEST_NAME
    if manifest_path.exists() and not os.access(manifest_path, os.W_OK):
        raise FreezeError(f"manifest already exists and is not writable: {manifest_path}")
    manifest_path.write_text(text, encoding="utf-8")
    result = FreezeResult(
        folder=folder,
        manifest_path=manifest_path,
        prereg_hash=prereg_hash_of_manifest(manifest_path),
        files=files,
        readonly=False,
    )
    if readonly:
        make_readonly(folder)
        result.readonly = True
    if register is not None:
        register_freeze(register, result)
    return result


def verify_dir(folder: Path | str, *, manifest: Path | str | None = None) -> FreezeResult:
    """Re-hash the folder and require an exact match to the stored manifest."""
    folder = Path(folder).resolve()
    manifest_path = Path(manifest).resolve() if manifest else folder / MANIFEST_NAME
    if not manifest_path.is_file():
        raise FreezeError(f"no manifest at {manifest_path}")
    recorded = parse_manifest_text(manifest_path.read_text(encoding="utf-8"))
    current = collect_file_hashes(folder)
    rec = {rel: digest for digest, rel in recorded}
    cur = {rel: digest for digest, rel in current}
    problems: list[str] = []
    for rel in sorted(set(rec) | set(cur)):
        if rel not in rec:
            problems.append(f"extra file not in manifest: {rel}")
        elif rel not in cur:
            problems.append(f"missing file listed in manifest: {rel}")
        elif rec[rel] != cur[rel]:
            problems.append(f"hash mismatch: {rel} (manifest {rec[rel]}, now {cur[rel]})")
    if problems:
        raise FreezeError("manifest verification failed:\n  " + "\n  ".join(problems))
    return FreezeResult(
        folder=folder,
        manifest_path=manifest_path,
        prereg_hash=prereg_hash_of_manifest(manifest_path),
        files=current,
        readonly=True,
    )


def register_freeze(store: Path | str, result: FreezeResult) -> Path:
    store = init_store(Path(store))
    dest = store / FREEZES_DIR / f"{result.prereg_hash}.json"
    write_json(
        dest,
        {
            "prereg_hash": result.prereg_hash,
            "folder": str(result.folder),
            "manifest_path": str(result.manifest_path),
            "n_files": len(result.files),
            "files": [{"sha256": digest, "path": rel} for digest, rel in result.files],
            "registered": now_iso(),
        },
        readonly=True,
    )
    return dest


def load_registered_hash(store: Path | str, prereg_hash: str) -> dict:
    store = Path(store).resolve()
    digest = hashutil.normalize_hash(prereg_hash)
    path = store / FREEZES_DIR / f"{digest}.json"
    if not path.is_file():
        raise FreezeError(f"prereg hash is not registered in {store}: {digest}")
    return json_load(path)


def json_load(path: Path) -> dict:
    import json

    return json.loads(path.read_text(encoding="utf-8"))


def resolve_prereg_hash(
    *,
    prereg: Path | str | None = None,
    prereg_hash: str | None = None,
    store: Path | str | None = None,
    verify: bool = True,
) -> str:
    """Return a prereg hash, checking the folder and/or the store registry."""
    from_dir = None
    if prereg is not None:
        folder = Path(prereg)
        result = verify_dir(folder) if verify else FreezeResult(
            folder=folder.resolve(),
            manifest_path=folder.resolve() / MANIFEST_NAME,
            prereg_hash=prereg_hash_of_manifest(folder.resolve() / MANIFEST_NAME),
        )
        from_dir = result.prereg_hash
    if prereg_hash:
        given = hashutil.normalize_hash(prereg_hash)
        if from_dir and given != from_dir:
            raise FreezeError(f"prereg hash {given} does not match verified folder hash {from_dir}")
        if from_dir:
            return given
        if store is not None:
            load_registered_hash(store, given)
            return given
        raise FreezeError(
            "a bare --prereg-hash must be registered in a --store, or paired with a --prereg folder"
        )
    if from_dir:
        return from_dir
    raise FreezeError("provide --prereg and/or --prereg-hash")
