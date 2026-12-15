from __future__ import annotations

import json
from pathlib import Path

import pytest

from preregkit.diff import DiffError, diff_tables


def _table(harness: str, rows: list[dict], pick=None) -> dict:
    return {"harness": harness, "pick": pick, "calls": rows}


ROW_A = {"candidate": "C1", "bar": "precision", "set": "practice", "N": 200, "verdict": "pass"}
ROW_B = {"candidate": "C1", "bar": "recall", "set": "practice", "N": 200, "verdict": "fail"}
ROW_C = {"candidate": "C2", "bar": "precision", "set": "practice", "N": 200, "verdict": "pass"}


def test_full_agreement_names_pick():
    a = _table("north", [ROW_A, ROW_B, ROW_C], pick="C2")
    b = _table("south", [ROW_A, ROW_B, ROW_C], pick="C2")
    report = diff_tables([a, b])
    assert report["n_agree"] == 3
    assert report["n_disagree"] == 0
    assert report["agreed_pick"] == "C2"


def test_disagreement_and_no_pick_when_picks_differ():
    south_rows = [dict(ROW_A), dict(ROW_B), dict(ROW_C)]
    south_rows[0] = dict(ROW_A, verdict="fail")
    a = _table("north", [ROW_A, ROW_B, ROW_C], pick="C2")
    b = _table("south", south_rows, pick="C1")
    report = diff_tables([a, b])
    assert report["n_disagree"] == 1
    assert report["n_agree"] == 2
    assert report["agreed_pick"] is None
    assert report["disagreements"][0]["verdicts"]["north"] == "pass"
    assert report["disagreements"][0]["verdicts"]["south"] == "fail"


def test_missing_call_and_null_pick(tmp_path: Path):
    a = _table("north", [ROW_A, ROW_B], pick=None)
    b = _table("south", [ROW_A], pick=None)
    north = tmp_path / "north.json"
    south = tmp_path / "south.json"
    north.write_text(json.dumps(a) + "\n", encoding="utf-8")
    south.write_text(json.dumps(b) + "\n", encoding="utf-8")
    report = diff_tables([north, south])
    assert report["n_disagree"] == 1
    assert report["missing"]
    assert report["agreed_pick"] is None
    assert "did not name a pick" in report["pick_note"]


def test_boolean_pass_column_and_csv(tmp_path: Path):
    csv_path = tmp_path / "north.csv"
    csv_path.write_text(
        "candidate,bar,set,N,pass\nC1,precision,practice,200,true\nC1,recall,practice,200,false\n",
        encoding="utf-8",
    )
    other = _table(
        "south",
        [
            {"candidate": "C1", "bar": "precision", "set": "practice", "N": 200, "verdict": "pass"},
            {"candidate": "C1", "bar": "recall", "set": "practice", "N": 200, "verdict": "fail"},
        ],
        pick=None,
    )
    report = diff_tables([csv_path, other])
    assert report["n_agree"] == 2
    assert report["n_disagree"] == 0


def test_needs_two_tables():
    with pytest.raises(DiffError, match="at least two"):
        diff_tables([_table("north", [ROW_A])])
