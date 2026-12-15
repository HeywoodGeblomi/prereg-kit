from __future__ import annotations

import sys
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from preregkit.paths import make_writable  # noqa: E402


@pytest.fixture(autouse=True)
def _writable_tmp(tmp_path: Path):
    yield
    if tmp_path.exists():
        make_writable(tmp_path)


@pytest.fixture
def store(tmp_path: Path) -> Path:
    return tmp_path / "store"


@pytest.fixture
def prereg(tmp_path: Path) -> Path:
    folder = tmp_path / "prereg"
    folder.mkdir()
    (folder / "claims.md").write_text("claim: C2 will pass both bars.\n", encoding="utf-8")
    (folder / "bars.md").write_text("bars: precision, recall\n", encoding="utf-8")
    (folder / "limits.md").write_text("limits: 0.05 and 0.10 at 95% one-sided.\n", encoding="utf-8")
    (folder / "candidates.md").write_text("candidates: C1 C2 C3 C4\n", encoding="utf-8")
    return folder


@pytest.fixture
def cleanup_readonly():
    """Remember trees that were frozen so they can be edited or deleted."""
    paths: list[Path] = []

    def _track(path: Path) -> Path:
        paths.append(path)
        return path

    yield _track
    for path in paths:
        if path.exists():
            make_writable(path)
