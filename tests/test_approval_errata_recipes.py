from __future__ import annotations

from pathlib import Path

import pytest

from preregkit.approval import ApprovalError, make_approval, set_approver
from preregkit.errata import ErrataLog, ErratumError
from preregkit.freeze import freeze_dir
from preregkit.hashutil import sha256_text
from preregkit.ledger import TryLedger
from preregkit.paths import make_writable
from preregkit.publish import PublishLog
from preregkit.recipes import RecipeError, RecipeRegistry

RECIPE = sha256_text("recipe-v1")
AMBI = sha256_text("ambiguity-v1")
DATA = sha256_text("data-v1")
EARLY = "2020-01-01T00:00:00-05:00"


def _prep(prereg: Path, store: Path, cleanup_readonly) -> str:
    cleanup_readonly(prereg)
    digest = freeze_dir(prereg, register=store).prereg_hash
    reg = RecipeRegistry(store)
    reg.register(RECIPE, who="north", timestamp=EARLY, kind="recipe")
    reg.register(AMBI, who="north", timestamp=EARLY, kind="ambiguity")
    return digest


def test_approval_must_match_configured_approver_and_stores_quote_verbatim(store: Path):
    with pytest.raises(ApprovalError, match="no approver is configured"):
        make_approval(store, approver="Blam", quote="Go.", source="chat:1")
    set_approver(store, "Blam")
    quote = "  YES PLEASE.  \nKeep going."
    rec = make_approval(store, approver="Blam", quote=quote, source="cul-de-sac:msg-42")
    assert rec["quote"] == quote  # verbatim, including surrounding whitespace
    assert rec["source"] == "cul-de-sac:msg-42"
    assert rec["approver"] == "Blam"
    with pytest.raises(ApprovalError, match="agents cannot approve"):
        make_approval(store, approver="Toni", quote="I approve", source="chat:2")
    with pytest.raises(ApprovalError, match="quote is required"):
        make_approval(store, approver="Blam", quote="   ", source="chat:3")


def test_erratum_is_versioned_and_verify_fails_if_original_changes(
    prereg: Path, store: Path, cleanup_readonly
):
    _prep(prereg, store, cleanup_readonly)
    ledger = TryLedger.in_store(store, "main")
    entry = ledger.append(
        who="north", recipe_hash=RECIPE, ambiguity_hash=AMBI, data_hash=DATA, prereg=prereg, store=store
    )
    log = ErrataLog(store)
    v1 = log.add(text="First correction: typo in the note.", ref=entry.try_id, ledger="main", who="north")
    assert v1["version"] == 1
    assert v1["original_hash"] == entry.entry_hash
    v2 = log.add(text="Second correction: tighter wording.", ref=entry.try_id, ledger="main", who="north")
    assert v2["version"] == 2
    assert v2["seq"] == 2
    # Originals and old errata still verify.
    checked = log.verify()
    assert checked["ok"] is True and checked["n"] == 2
    # Tampering with the original ledger entry makes verify fail; the errata file is unchanged.
    lines = ledger.path.read_text(encoding="utf-8").splitlines()
    import json
    row = json.loads(lines[0])
    row["note"] = "tampered"
    lines[0] = json.dumps(row, separators=(",", ":"), sort_keys=True)
    ledger.path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    with pytest.raises(ErratumError, match="changed|entry_hash|chain"):
        log.verify()


def test_erratum_on_frozen_folder_fails_verify_if_folder_changes(
    prereg: Path, store: Path, cleanup_readonly
):
    digest = _prep(prereg, store, cleanup_readonly)
    log = ErrataLog(store)
    item = log.add(text="Clarify bar 1.", ref=digest, prereg=prereg, who="north")
    assert item["ref_type"] == "freeze"
    assert item["original_hash"] == digest
    log.verify()
    make_writable(prereg)
    (prereg / "claims.md").write_text("changed claim\n", encoding="utf-8")
    with pytest.raises(ErratumError, match="changed|mismatch"):
        log.verify()


def test_recipe_ambiguity_kinds_and_order(store: Path):
    reg = RecipeRegistry(store)
    later = "2026-01-01T00:00:00-05:00"
    with pytest.raises(RecipeError):
        reg.require_registered_before(recipe_hash=RECIPE, ambiguity_hash=AMBI, when=later)
    reg.register(RECIPE, who="north", timestamp=EARLY, kind="recipe")
    with pytest.raises(RecipeError, match="ambiguity"):
        reg.require_registered_before(recipe_hash=RECIPE, ambiguity_hash=AMBI, when=later)
    # Registering the same hash as the wrong kind does not satisfy the other kind.
    reg.register(AMBI, who="north", timestamp=EARLY, kind="recipe")
    with pytest.raises(RecipeError, match="ambiguity"):
        reg.require_registered_before(recipe_hash=RECIPE, ambiguity_hash=AMBI, when=later)
    reg.register(AMBI, who="north", timestamp=EARLY, kind="ambiguity")
    reg.require_registered_before(recipe_hash=RECIPE, ambiguity_hash=AMBI, when=later)
    # A when earlier than registration is not "before".
    assert reg.was_registered_before(RECIPE, "2010-01-01T00:00:00-05:00", kind="recipe") is False


def test_publish_can_carry_approval(store: Path):
    set_approver(store, "Blam")
    approval = make_approval(store, approver="Blam", quote="Ship the draft.", source="chat:9")
    entry = PublishLog(store).append(what="README draft", who="toni", approval=approval, destination="local")
    assert entry["publish_id"] == "P1"
    assert entry["approval"]["quote"] == "Ship the draft."
    PublishLog(store).verify()
