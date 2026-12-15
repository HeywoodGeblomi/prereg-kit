"""Read-only helpers and a small on-disk store layout."""

from __future__ import annotations

import json
import os
import stat
from datetime import datetime
from pathlib import Path
from typing import Any

STORE_META = "preregkit.json"
FREEZES_DIR = "freezes"
LEDGERS_DIR = "ledgers"
SEALS_DIR = "seals"
ESCROW_DIR = "escrow"
RECIPES_DIR = "recipes"
ERRATA_DIR = "errata"
PUBLISHES_DIR = "publishes"


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def parse_iso(value: str) -> datetime:
    """Parse an ISO-8601 timestamp (accepts a trailing Z)."""
    text = str(value).strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    return datetime.fromisoformat(text)


def ensure_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


def is_readonly(path: Path) -> bool:
    mode = path.stat().st_mode
    if path.is_dir():
        return not (mode & stat.S_IWUSR)
    return not (mode & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH))


def make_readonly(path: Path) -> None:
    """Make a file or a tree read-only (owner/group/other write bits off)."""
    path = path.resolve()
    if path.is_file() or path.is_symlink():
        _chmod_file_ro(path)
        return
    if not path.is_dir():
        raise FileNotFoundError(path)
    for root, dirs, files in os.walk(path, topdown=False, followlinks=False):
        root_path = Path(root)
        for name in files:
            _chmod_file_ro(root_path / name)
        for name in dirs:
            _chmod_dir_ro(root_path / name)
    _chmod_dir_ro(path)


def make_writable(path: Path) -> None:
    """Restore owner write bits so a test or an explicit unfreeze can edit."""
    path = path.resolve()
    if path.is_file():
        mode = path.stat().st_mode
        path.chmod(mode | stat.S_IWUSR)
        return
    for root, dirs, files in os.walk(path, topdown=True, followlinks=False):
        root_path = Path(root)
        root_path.chmod(root_path.stat().st_mode | stat.S_IWUSR)
        for name in files:
            file_path = root_path / name
            if file_path.is_symlink():
                continue
            file_path.chmod(file_path.stat().st_mode | stat.S_IWUSR)


def _chmod_file_ro(path: Path) -> None:
    if path.is_symlink():
        return
    mode = path.stat().st_mode
    path.chmod(mode & ~stat.S_IWUSR & ~stat.S_IWGRP & ~stat.S_IWOTH)


def _chmod_dir_ro(path: Path) -> None:
    if path.is_symlink():
        return
    mode = path.stat().st_mode
    path.chmod((mode & ~stat.S_IWUSR & ~stat.S_IWGRP & ~stat.S_IWOTH) | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def write_json(path: Path, obj: Any, *, readonly: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(obj, indent=2, sort_keys=True) + "\n"
    path.write_text(text, encoding="utf-8")
    if readonly:
        _chmod_file_ro(path)


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def init_store(store: Path, *, approver: str | None = None) -> Path:
    store = store.resolve()
    ensure_dir(store)
    ensure_dir(store / FREEZES_DIR)
    ensure_dir(store / LEDGERS_DIR)
    ensure_dir(store / SEALS_DIR)
    ensure_dir(store / ESCROW_DIR)
    ensure_dir(store / RECIPES_DIR)
    ensure_dir(store / ERRATA_DIR)
    ensure_dir(store / PUBLISHES_DIR)
    meta = store / STORE_META
    if not meta.exists():
        record = {"version": 1, "created": now_iso(), "tool": "preregkit"}
        if approver:
            record["approver"] = str(approver).strip()
        write_json(meta, record)
    elif approver:
        data = read_json(meta)
        data["approver"] = str(approver).strip()
        write_json(meta, data)
    return store
