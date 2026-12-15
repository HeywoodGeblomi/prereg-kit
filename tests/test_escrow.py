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


def test_non_blind_commit_requires_reason_and_feeds_diff(tmp_path: Path):
    escrow = Escrow(tmp_path / "session")
    escrow.init(["north", "south"])
    north = _table(tmp_path / "north.json", "north")
    # reuse simple tables with calls for a later diff
    import json
    def write(path, harness, verdict, blind=True, reason=""):
        path.write_text(json.dumps({
            "harness": harness,
            "pick": "C2",
            "blind": blind,
            "reason": reason,
            "calls": [{"candidate": "C2", "bar": "precision", "set": "practice", "N": 200, "verdict": verdict}],
        }) + "\n", encoding="utf-8")
        return path
    north = write(tmp_path / "north.json", "north", "pass")
    south = write(tmp_path / "south.json", "south", "pass", blind=False, reason="saw another harness's results before locking")
    with pytest.raises(EscrowError, match="reason"):
        escrow.commit("south", south, blind=False)
    escrow.commit("north", north, blind=True)
    escrow.commit("south", south, blind=False, reason="saw another harness's results before locking")
    flags = escrow.blindness()
    assert flags["north"]["blind"] is True
    assert flags["south"]["blind"] is False
    from preregkit.diff import diff_tables
    report = diff_tables([north, south], blindness=flags)
    assert report["non_blind"][0]["harness"] == "south"
    assert "saw another harness" in report["non_blind"][0]["reason"]
