from __future__ import annotations

import runpy
import sys
from pathlib import Path

import pytest

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "synthetic_eval" / "run_example.py"


def test_worked_example_runs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]):
    # Run in the example's own _run directory (the script manages it).
    # Ensure the script is present and finishes with "done."
    assert EXAMPLE.is_file()
    # The example writes next to itself; that's fine and is gitignored via _run if we add it.
    monkeypatch.chdir(EXAMPLE.parent)
    # runpy in-process so coverage / path stay simple
    sys.argv = [str(EXAMPLE)]
    try:
        runpy.run_path(str(EXAMPLE), run_name="__main__")
    except SystemExit as exc:
        assert exc.code in (0, None)
    out = capsys.readouterr().out
    assert "prereg hash:" in out
    assert "early reveal refused" in out
    assert "agreed_pick=C2" in out
    assert "second open refused" in out
    assert "done." in out
    # Confirm no real-evaluation leftovers: the example folder should not contain
    # a pre-baked FROZEN.sha256 with outside hashes.
    assert not (EXAMPLE.parent / "FROZEN.sha256").exists()
