from __future__ import annotations

from pathlib import Path

import pytest

from preregkit.approval import make_approval, set_approver
from preregkit.freeze import freeze_dir
from preregkit.hashutil import sha256_text
from preregkit.recipes import RecipeRegistry
from preregkit.unlock import SealStore, UnlockError
from preregkit.paths import make_writable


def _ready(prereg: Path, store: Path, cleanup_readonly) -> str:
    cleanup_readonly(prereg)
    return freeze_dir(prereg, register=store).prereg_hash


def _hashes(store: Path):
    recipe, ambi = sha256_text("recipe"), sha256_text("ambiguity")
    early = "2020-01-01T00:00:00-05:00"
    reg = RecipeRegistry(store)
    reg.register(recipe, who="north", timestamp=early, kind="recipe")
    reg.register(ambi, who="north", timestamp=early, kind="ambiguity")
    return recipe, ambi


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


def test_oneshot_requires_approval_and_registered_hashes(prereg: Path, store: Path, tmp_path: Path, cleanup_readonly):
    prereg_hash = _ready(prereg, store, cleanup_readonly)
    set_approver(store, "Blam")
    recipe, ambi = _hashes(store)
    data = tmp_path / "holdout"
    data.mkdir()
    (data / "mail.txt").write_text("secret inbox\n", encoding="utf-8")
    seals = SealStore(store)
    seals.seal("holdout", data, prereg_hash=prereg_hash, prereg=prereg, one_shot=True)
    with pytest.raises(UnlockError, match="approval"):
        seals.open("holdout", prereg_hash=prereg_hash, who="north")
    approval = make_approval(store, approver="Blam", quote="Go ahead.", source="chat:msg-1")
    # Wrong approver rejected at make_approval; also refused at open if tampered
    seals.open(
        "holdout",
        prereg_hash=prereg_hash,
        who="north",
        approval=approval,
        recipe_hash=recipe,
        ambiguity_hash=ambi,
    )
    with pytest.raises(UnlockError, match="already opened"):
        seals.open(
            "holdout",
            prereg_hash=prereg_hash,
            who="south",
            approval=approval,
            recipe_hash=recipe,
            ambiguity_hash=ambi,
        )
    listed = seals.status()
    assert isinstance(listed, list)
    assert any(item.name == "holdout" and item.one_shot for item in listed)


def test_failed_integrity_check_does_not_burn_oneshot(prereg: Path, store: Path, tmp_path: Path, cleanup_readonly):
    prereg_hash = _ready(prereg, store, cleanup_readonly)
    set_approver(store, "Blam")
    recipe, ambi = _hashes(store)
    data = tmp_path / "holdout"
    data.mkdir()
    (data / "mail.txt").write_text("secret inbox\n", encoding="utf-8")
    seals = SealStore(store)
    seals.seal("holdout", data, prereg=prereg, one_shot=True)
    # Tamper the sealed payload after the seal hash was recorded.
    payload = Path(seals.status("holdout").payload_dir)
    make_writable(payload)
    (payload / "mail.txt").write_text("tampered\n", encoding="utf-8")
    approval = make_approval(store, approver="Blam", quote="Go ahead.", source="chat:msg-1")
    with pytest.raises(UnlockError, match="payload hash has changed"):
        seals.open(
            "holdout",
            prereg_hash=prereg_hash,
            approval=approval,
            recipe_hash=recipe,
            ambiguity_hash=ambi,
        )
    status = seals.status("holdout")
    assert status.openings == []  # shot was not burned


def test_scoring_open_blocked_without_registered_hashes(prereg: Path, store: Path, tmp_path: Path, cleanup_readonly):
    prereg_hash = _ready(prereg, store, cleanup_readonly)
    data = tmp_path / "practice"
    data.mkdir()
    (data / "mail.txt").write_text("inbox\n", encoding="utf-8")
    seals = SealStore(store)
    seals.seal("practice", data, prereg=prereg, one_shot=False)
    with pytest.raises(UnlockError, match="registered before|require a recipe"):
        seals.open(
            "practice",
            prereg_hash=prereg_hash,
            for_scoring=True,
            recipe_hash=sha256_text("r"),
            ambiguity_hash=sha256_text("a"),
        )


def test_existing_dest_does_not_burn_oneshot(prereg: Path, store: Path, tmp_path: Path, cleanup_readonly):
    prereg_hash = _ready(prereg, store, cleanup_readonly)
    set_approver(store, "Blam")
    recipe, ambi = _hashes(store)
    data = tmp_path / "holdout"
    data.mkdir()
    (data / "mail.txt").write_text("secret inbox\n", encoding="utf-8")
    seals = SealStore(store)
    seals.seal("holdout", data, prereg=prereg, one_shot=True)
    approval = make_approval(store, approver="Blam", quote="Go ahead.", source="chat:msg-1")
    taken = tmp_path / "taken"
    taken.mkdir()
    (taken / "x.txt").write_text("already here\n", encoding="utf-8")
    kw = dict(prereg_hash=prereg_hash, approval=approval, recipe_hash=recipe, ambiguity_hash=ambi)
    with pytest.raises(UnlockError, match="destination already exists"):
        seals.open("holdout", dest=taken, **kw)
    assert seals.status("holdout").openings == []  # shot was not burned
    out = seals.open("holdout", dest=tmp_path / "fresh", **kw)
    assert (out / "mail.txt").read_text(encoding="utf-8") == "secret inbox\n"
    assert len(seals.status("holdout").openings) == 1
