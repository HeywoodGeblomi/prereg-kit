#!/usr/bin/env python3
"""Worked example: a toy two-harness eval on synthetic mailbox scores only."""

from __future__ import annotations

import json
import sys
from pathlib import Path

# Allow running from a source checkout without installation.
ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
if SRC.is_dir():
    sys.path.insert(0, str(SRC))

from preregkit import (  # noqa: E402
    Escrow,
    RecipeRegistry,
    SealStore,
    TryLedger,
    clustered_bootstrap_upper,
    diff_tables,
    exact_upper,
    freeze_dir,
    make_approval,
    set_approver,
)
from preregkit.escrow import EscrowError  # noqa: E402
from preregkit.hashutil import sha256_file, sha256_text  # noqa: E402
from preregkit.paths import init_store  # noqa: E402
from preregkit.unlock import UnlockError  # noqa: E402

CANDIDATES = ["C1", "C2", "C3", "C4"]
BARS = ["precision", "recall"]
SETS = ["practice", "holdout-preview"]  # preview scores are synthetic stand-ins, not a real holdout open
SIZES = [200, 800]


def write_prereg(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "claims.md").write_text(
        "# Claims\n\n"
        "A candidate passes only if both bars pass on the practice mailbox "
        "at both sample sizes. The holdout mailbox is opened once, after a pick.\n",
        encoding="utf-8",
    )
    (folder / "bars.md").write_text(
        "# Bars\n\n- precision: exact upper bound on the error rate <= 0.05\n"
        "- recall: exact upper bound on the miss rate <= 0.10\n",
        encoding="utf-8",
    )
    (folder / "limits.md").write_text(
        "# Limits\n\nOne-sided exact bound at confidence 0.95, plus a clustered bootstrap.\n",
        encoding="utf-8",
    )
    (folder / "candidates.md").write_text(
        "# Candidates\n\n- C1: keyword list\n- C2: bag-of-words\n"
        "- C3: character n-grams\n- C4: tiny transformer\n",
        encoding="utf-8",
    )


def write_mailbox(folder: Path, label: str, n: int) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "messages.json").write_text(
        json.dumps(
            {
                "label": label,
                "n": n,
                "messages": [{"id": i, "text": f"synthetic message {i} for {label}"} for i in range(n)],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )


def call_table(harness: str, flip: bool = False) -> dict:
    """Deterministic synthetic verdicts. C2 passes every call; others fail recall at N=800."""
    calls = []
    for candidate in CANDIDATES:
        for bar in BARS:
            for mailbox in SETS:
                for size in SIZES:
                    verdict = "pass"
                    if candidate != "C2" and bar == "recall" and size == 800:
                        verdict = "fail"
                    if flip and candidate == "C2" and bar == "precision" and size == 200 and mailbox == "practice":
                        verdict = "fail"
                    calls.append(
                        {
                            "candidate": candidate,
                            "bar": bar,
                            "set": mailbox,
                            "N": size,
                            "verdict": verdict,
                        }
                    )
    pick = "C2" if not flip else None
    return {"harness": harness, "pick": pick, "calls": calls}


def main() -> int:
    base = Path(__file__).resolve().parent / "_run"
    if base.exists():
        import shutil
        from preregkit.paths import make_writable

        make_writable(base)
        shutil.rmtree(base)
    prereg = base / "prereg"
    store = base / "store"
    data = base / "data"
    write_prereg(prereg)
    write_mailbox(data / "practice", "practice", 40)
    write_mailbox(data / "holdout", "holdout", 40)
    init_store(store, approver="Blam")
    set_approver(store, "Blam")

    print("== 1. freeze ==")
    print(f"  preregkit freeze {prereg} --register {store}")
    frozen = freeze_dir(prereg, register=store)
    print(f"  prereg hash: {frozen.prereg_hash}")
    print(f"  files: {len(frozen.files)}")

    print("== 2. seal practice (re-openable) and holdout (one-shot) ==")
    seals = SealStore(store)
    seals.seal("practice", data / "practice", prereg=prereg, one_shot=False)
    seals.seal("holdout", data / "holdout", prereg=prereg, one_shot=True)
    practice_copy = base / "opened" / "practice"
    opened = seals.open("practice", prereg_hash=frozen.prereg_hash, dest=practice_copy, who="north")
    print(f"  opened practice at {opened}")
    data_hash = sha256_file(practice_copy / "messages.json")

    print("== 3. score (synthetic tables) and log the try ==")
    north = call_table("north")
    south = call_table("south")
    north_path = base / "tables" / "north.json"
    south_path = base / "tables" / "south.json"
    north_path.parent.mkdir(parents=True)
    north_path.write_text(json.dumps(north, indent=2) + "\n", encoding="utf-8")
    south_path.write_text(json.dumps(south, indent=2) + "\n", encoding="utf-8")
    recipe = sha256_text("synthetic-spam-v1")
    ambi = sha256_text("synthetic-spam-ambiguity-v1")
    early = "2020-01-01T00:00:00-05:00"
    registry = RecipeRegistry(store)
    registry.register(recipe, who="north", timestamp=early, kind="recipe")
    registry.register(ambi, who="north", timestamp=early, kind="ambiguity")
    # Exploratory recipe is registered too so it can be logged as scored.
    explor_recipe = sha256_text("synthetic-spam-exploratory-note")
    explor_ambi = sha256_text("synthetic-spam-exploratory-ambiguity")
    registry.register(explor_recipe, who="north", timestamp=early, kind="recipe")
    registry.register(explor_ambi, who="north", timestamp=early, kind="ambiguity")
    main_ledger = TryLedger.in_store(store, "main")
    entry = main_ledger.append(
        who="north+south",
        recipe_hash=recipe,
        ambiguity_hash=ambi,
        data_hash=data_hash,
        prereg=prereg,
        store=store,
        note="practice scoring of four frozen candidates",
    )
    print(f"  logged {entry.try_id} on main, entry_hash={entry.entry_hash}")
    explor = TryLedger.in_store(store, "exploratory")
    explor.append(
        who="north",
        recipe_hash=explor_recipe,
        ambiguity_hash=explor_ambi,
        data_hash=data_hash,
        prereg=prereg,
        store=store,
        note="report-only note; separate ledger",
    )
    print(f"  exploratory ledger is a separate chain ({explor.path.name})")

    print("== 4. escrow: refuse an early reveal, then commit both and reveal ==")
    escrow = Escrow.in_store(store, "run1")
    escrow.init(["north", "south"], prereg_hash=frozen.prereg_hash)
    escrow.commit("north", north_path)
    try:
        escrow.reveal("north", north_path)
        raise SystemExit("early reveal should have been refused")
    except EscrowError as exc:
        print(f"  early reveal refused: {exc}")
    escrow.commit("south", south_path)
    escrow.reveal("north", north_path)
    escrow.reveal("south", south_path)
    print("  both tables revealed after both commits")

    print("== 5. diff ==")
    report = diff_tables([north_path, south_path])
    print(f"  agree {report['n_agree']}/{report['n_calls']}; agreed_pick={report['agreed_pick']}")
    south_bad = call_table("south", flip=True)
    south_bad_path = base / "tables" / "south_disagrees.json"
    south_bad_path.write_text(json.dumps(south_bad, indent=2) + "\n", encoding="utf-8")
    disagree = diff_tables([north_path, south_bad_path])
    print(
        f"  disagreement demo: n_disagree={disagree['n_disagree']}, "
        f"agreed_pick={disagree['agreed_pick']}"
    )
    # Same pick field on both tables, but one mismatched call: still no pick.
    south_same_pick = call_table("south")
    south_same_pick["calls"][0]["verdict"] = "fail"
    south_same_pick["pick"] = "C2"
    south_same_path = base / "tables" / "south_same_pick_disagrees.json"
    south_same_path.write_text(json.dumps(south_same_pick, indent=2) + "\n", encoding="utf-8")
    same_pick = diff_tables([north_path, south_same_path])
    print(
        f"  both named C2 but one call mismatched: n_disagree={same_pick['n_disagree']}, "
        f"agreed_pick={same_pick['agreed_pick']}"
    )

    print("== 6. limits ==")
    bound = exact_upper(2, 80, conf=0.95)
    boot = clustered_bootstrap_upper([0, 1, 0, 1], [10, 10, 10, 10], seed=7)
    print(f"  exact_upper(2, 80) = {bound:.6f}")
    print(f"  bootstrap upper (seed=7, engine={boot['engine']}) = {boot['upper']:.6f}")

    print("== 7. one-shot holdout ==")
    approval = make_approval(
        store,
        approver="Blam",
        quote="Open the holdout once, after the pick.",
        source="synthetic-eval:example",
    )
    holdout = seals.open(
        "holdout",
        prereg_hash=frozen.prereg_hash,
        dest=base / "opened" / "holdout",
        who="north",
        approval=approval,
        recipe_hash=recipe,
        ambiguity_hash=ambi,
    )
    print(f"  opened holdout once at {holdout}")
    try:
        seals.open(
            "holdout",
            prereg_hash=frozen.prereg_hash,
            who="south",
            approval=approval,
            recipe_hash=recipe,
            ambiguity_hash=ambi,
        )
        raise SystemExit("second holdout open should have been refused")
    except UnlockError as exc:
        print(f"  second open refused: {exc}")

    print("done.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
