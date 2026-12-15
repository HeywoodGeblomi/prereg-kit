from __future__ import annotations

from pathlib import Path

import pytest

from preregkit.freeze import freeze_dir
from preregkit.hashutil import sha256_text
from preregkit.unlock import SealStore, UnlockError


def _ready(prereg: Path, store: Path, cleanup_readonly) -> str:
    cleanup_readonly(prereg)
    return freeze_dir(prereg, register=store).prereg_hash


def test_open_requires_correct_prereg_hash(prereg: Path, store: Path, tmp_path: Path, cleanup_readonly):
    prereg_hash = _ready(prereg, store, cleanup_readonly)
    data = tmp_path / "practice"
    data.mkdir()
    (data / "mail.txt").write_text("inbox\n", encoding="utf-8")
    seals = SealStore(store)
    seals.seal("practice", data, prereg=prereg, one_shot=False)
    with pytest.raises(UnlockError, match="bound to prereg"):
        seals.open("practice", prereg_hash=sha256_text("wrong-hash"))
    path = seals.open("practice", prereg_hash=prereg_hash, dest=tmp_path / "out" / "practice")
    assert (path / "mail.txt").read_text(encoding="utf-8") == "inbox\n"
    # Re-open of a non-one-shot set is allowed
    seals.open("practice", prereg=prereg)
    status = seals.status("practice")
    assert len(status.openings) == 2


def test_oneshot_refuses_second_open(prereg: Path, store: Path, tmp_path: Path, cleanup_readonly):
    prereg_hash = _ready(prereg, store, cleanup_readonly)
    data = tmp_path / "holdout"
    data.mkdir()
    (data / "mail.txt").write_text("secret inbox\n", encoding="utf-8")
    seals = SealStore(store)
    seals.seal("holdout", data, prereg_hash=prereg_hash, prereg=prereg, one_shot=True)
    seals.open("holdout", prereg_hash=prereg_hash, who="north")
    with pytest.raises(UnlockError, match="already opened"):
        seals.open("holdout", prereg_hash=prereg_hash, who="south")
    listed = seals.status()
    assert isinstance(listed, list)
    assert any(item.name == "holdout" and item.one_shot for item in listed)
