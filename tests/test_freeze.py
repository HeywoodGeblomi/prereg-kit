from __future__ import annotations

from pathlib import Path

import pytest

from preregkit.freeze import FreezeError, freeze_dir, prereg_hash_of_manifest, verify_dir
from preregkit.hashutil import sha256_file
from preregkit.paths import make_writable


def test_freeze_and_verify_roundtrip(prereg: Path, cleanup_readonly):
    cleanup_readonly(prereg)
    result = freeze_dir(prereg)
    assert result.readonly
    assert (prereg / "FROZEN.sha256").is_file()
    assert result.prereg_hash == sha256_file(prereg / "FROZEN.sha256")
    assert result.prereg_hash == prereg_hash_of_manifest(prereg / "FROZEN.sha256")
    assert len(result.files) == 4
    verified = verify_dir(prereg)
    assert verified.prereg_hash == result.prereg_hash
    # GNU sha256sum style: two spaces, ./paths, trailing newline
    text = (prereg / "FROZEN.sha256").read_text(encoding="utf-8")
    assert text.endswith("\n")
    for line in text.splitlines():
        assert "  ./" in line


def test_verify_detects_tamper(prereg: Path, cleanup_readonly):
    cleanup_readonly(prereg)
    freeze_dir(prereg)
    make_writable(prereg)
    (prereg / "claims.md").write_text("tampered\n", encoding="utf-8")
    with pytest.raises(FreezeError, match="hash mismatch"):
        verify_dir(prereg)


def test_verify_detects_extra_and_missing(prereg: Path, cleanup_readonly, tmp_path: Path):
    cleanup_readonly(prereg)
    freeze_dir(prereg)
    make_writable(prereg)
    (prereg / "extra.md").write_text("nope\n", encoding="utf-8")
    with pytest.raises(FreezeError, match="extra file"):
        verify_dir(prereg)
    (prereg / "extra.md").unlink()
    (prereg / "claims.md").unlink()
    with pytest.raises(FreezeError, match="missing file"):
        verify_dir(prereg)


def test_freeze_refuses_symlink(prereg: Path, tmp_path: Path):
    target = tmp_path / "outside.txt"
    target.write_text("secret\n", encoding="utf-8")
    (prereg / "link.md").symlink_to(target)
    with pytest.raises(FreezeError, match="symlink"):
        freeze_dir(prereg, readonly=False)


def test_register_and_empty_folder(tmp_path: Path, prereg: Path, cleanup_readonly, store: Path):
    cleanup_readonly(prereg)
    result = freeze_dir(prereg, register=store)
    registered = store / "freezes" / f"{result.prereg_hash}.json"
    assert registered.is_file()
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(FreezeError, match="no files"):
        freeze_dir(empty, readonly=False)


def test_nested_files_are_hashed(tmp_path: Path, cleanup_readonly):
    folder = tmp_path / "prereg"
    (folder / "sub").mkdir(parents=True)
    (folder / "sub" / "limits.md").write_text("nested\n", encoding="utf-8")
    (folder / "claims.md").write_text("root\n", encoding="utf-8")
    cleanup_readonly(folder)
    result = freeze_dir(folder)
    rels = [rel for _, rel in result.files]
    assert "./sub/limits.md" in rels
    assert "./claims.md" in rels
