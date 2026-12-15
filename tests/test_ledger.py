from __future__ import annotations

import json
from pathlib import Path

import pytest

from preregkit.freeze import freeze_dir
from preregkit.hashutil import ZERO_HASH, sha256_text
from preregkit.ledger import LedgerError, TryLedger
from preregkit.paths import make_writable

RECIPE = sha256_text("recipe-v1")
DATA = sha256_text("data-v1")


def _freeze(prereg: Path, store: Path, cleanup_readonly) -> str:
    cleanup_readonly(prereg)
    return freeze_dir(prereg, register=store).prereg_hash


def test_append_chain_and_prefixes(prereg: Path, store: Path, cleanup_readonly):
    _freeze(prereg, store, cleanup_readonly)
    main = TryLedger.in_store(store, "main")
    first = main.append(who="north", recipe_hash=RECIPE, data_hash=DATA, prereg=prereg, store=store)
    second = main.append(who="south", recipe_hash=RECIPE, data_hash=DATA, prereg=prereg, store=store)
    assert first.try_id == "T1"
    assert second.try_id == "T2"
    assert first.prev_hash == ZERO_HASH
    assert second.prev_hash == first.entry_hash
    assert first.seq == 1 and second.seq == 2
    main.verify()
    explor = TryLedger.in_store(store, "exploratory")
    e1 = explor.append(who="north", recipe_hash=RECIPE, data_hash=DATA, prereg=prereg, store=store)
    assert e1.try_id == "E1"
    # Separate files, separate chains
    assert main.path != explor.path
    assert len(main.read_all()) == 2
    assert len(explor.read_all()) == 1


def test_requires_frozen_prereg(prereg: Path, store: Path, cleanup_readonly, tmp_path: Path):
    ledger = TryLedger(tmp_path / "main.jsonl", name="main")
    with pytest.raises(LedgerError, match="frozen prereg"):
        ledger.append(who="north", recipe_hash=RECIPE, data_hash=DATA, prereg_hash=sha256_text("nope"))
    # Unfrozen folder is not enough
    with pytest.raises(LedgerError):
        ledger.append(who="north", recipe_hash=RECIPE, data_hash=DATA, prereg=prereg)
    _freeze(prereg, store, cleanup_readonly)
    # Bare hash without store registration is refused
    digest = sha256_text("not-registered")
    with pytest.raises(LedgerError):
        TryLedger.in_store(store, "main").append(
            who="north", recipe_hash=RECIPE, data_hash=DATA, prereg_hash=digest, store=store
        )
    # Registered hash works without re-passing the folder
    from preregkit.freeze import prereg_hash_of_manifest

    prereg_hash = prereg_hash_of_manifest(prereg / "FROZEN.sha256")
    entry = TryLedger.in_store(store, "main").append(
        who="north", recipe_hash=RECIPE, data_hash=DATA, prereg_hash=prereg_hash, store=store
    )
    assert entry.prereg_hash == prereg_hash


def test_detects_tampered_chain(prereg: Path, store: Path, cleanup_readonly):
    _freeze(prereg, store, cleanup_readonly)
    ledger = TryLedger.in_store(store, "main")
    ledger.append(who="north", recipe_hash=RECIPE, data_hash=DATA, prereg=prereg, store=store)
    ledger.append(who="south", recipe_hash=RECIPE, data_hash=DATA, prereg=prereg, store=store)
    lines = ledger.path.read_text(encoding="utf-8").splitlines()
    row = json.loads(lines[0])
    row["who"] = "intruder"
    lines[0] = json.dumps(row, separators=(",", ":"), sort_keys=True)
    ledger.path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    with pytest.raises(LedgerError, match="entry_hash mismatch"):
        ledger.verify()


def test_duplicate_try_id_refused(prereg: Path, store: Path, cleanup_readonly):
    _freeze(prereg, store, cleanup_readonly)
    ledger = TryLedger.in_store(store, "main")
    ledger.append(who="north", recipe_hash=RECIPE, data_hash=DATA, prereg=prereg, store=store, try_id="T1")
    with pytest.raises(LedgerError, match="already present"):
        ledger.append(who="south", recipe_hash=RECIPE, data_hash=DATA, prereg=prereg, store=store, try_id="T1")
