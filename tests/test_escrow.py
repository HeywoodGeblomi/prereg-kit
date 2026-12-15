from __future__ import annotations

import json
from pathlib import Path

import pytest

from preregkit.escrow import Escrow, EscrowError
from preregkit.hashutil import sha256_file, sha256_text


def _table(path: Path, tag: str) -> Path:
    path.write_text(json.dumps({"harness": tag, "calls": []}) + "\n", encoding="utf-8")
    return path


def test_refuse_reveal_before_all_commits(tmp_path: Path):
    escrow = Escrow(tmp_path / "session")
    escrow.init(["north", "south"], prereg_hash=sha256_text("prereg"))
    north = _table(tmp_path / "north.json", "north")
    south = _table(tmp_path / "south.json", "south")
    escrow.commit("north", north)
    with pytest.raises(EscrowError, match="refuse reveal"):
        escrow.reveal("north", north)
    escrow.commit("south", south)
    revealed = escrow.reveal("north", north)
    assert sha256_file(Path(revealed["path"])) == sha256_file(north)
    escrow.reveal("south", south)
    assert escrow.status().all_committed
    assert set(escrow.status().revealed) == {"north", "south"}


def test_reveal_must_match_committed_hash(tmp_path: Path):
    escrow = Escrow.in_store(tmp_path / "store", "run1")
    escrow.init(["north", "south"])
    north = _table(tmp_path / "north.json", "north")
    south = _table(tmp_path / "south.json", "south")
    escrow.commit("north", north)
    escrow.commit("south", south)
    # Same path recommit is idempotent
    again = escrow.commit("north", north)
    assert again["table_hash"] == sha256_file(north)
    # A different table for the same harness is refused at commit
    other = _table(tmp_path / "north2.json", "north-changed")
    with pytest.raises(EscrowError, match="already committed"):
        escrow.commit("north", other)
    # Tampering after commit is refused at reveal
    north.write_text(json.dumps({"harness": "north", "calls": ["tamper"]}) + "\n", encoding="utf-8")
    with pytest.raises(EscrowError, match="does not match"):
        escrow.reveal("north", north)


def test_unknown_harness_refused(tmp_path: Path):
    escrow = Escrow(tmp_path / "session")
    escrow.init(["north"])
    table = _table(tmp_path / "west.json", "west")
    with pytest.raises(EscrowError, match="not an expected harness"):
        escrow.commit("west", table)
