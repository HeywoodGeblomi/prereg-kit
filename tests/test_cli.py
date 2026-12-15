from __future__ import annotations

import json
from pathlib import Path

from preregkit.cli import main
from preregkit.hashutil import sha256_text
from preregkit.paths import make_writable


def _run(argv: list[str]) -> tuple[int, dict | str, str]:
    import io
    from contextlib import redirect_stderr, redirect_stdout

    out = io.StringIO()
    err = io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(argv)
    stdout = out.getvalue()
    parsed: dict | str
    try:
        parsed = json.loads(stdout) if stdout.strip() else {}
    except json.JSONDecodeError:
        parsed = stdout
    return code, parsed, err.getvalue()


def test_cli_freeze_verify_try_unlock_escrow_diff_stats(tmp_path: Path, prereg: Path, store: Path):
    code, data, err = _run(["init", str(store)])
    assert code == 0 and Path(data["store"]).is_dir()

    code, frozen, err = _run(["freeze", str(prereg), "--register", str(store), "--json"])
    assert code == 0
    prereg_hash = frozen["prereg_hash"]
    # tmp_path cleanup needs write bits
    make_writable(prereg)

    code, verified, err = _run(["verify", str(prereg), "--json"])
    assert code == 0 and verified["ok"] is True and verified["prereg_hash"] == prereg_hash

    practice = tmp_path / "practice"
    practice.mkdir()
    (practice / "x.txt").write_text("hello\n", encoding="utf-8")
    code, sealed, err = _run(
        ["unlock", "seal", "--store", str(store), "--name", "practice", "--data", str(practice), "--prereg", str(prereg)]
    )
    assert code == 0 and sealed["name"] == "practice"

    dest = tmp_path / "opened"
    code, opened, err = _run(
        [
            "unlock",
            "open",
            "--store",
            str(store),
            "--name",
            "practice",
            "--prereg-hash",
            prereg_hash,
            "--dest",
            str(dest),
        ]
    )
    assert code == 0 and Path(opened["path"]).is_dir()

    recipe = sha256_text("r")
    ambi = sha256_text("a")
    data_hash = sha256_text("d")
    early = "2020-01-01T00:00:00-05:00"
    code, _, err = _run(
        ["recipe", "register", "--store", str(store), "--hash", recipe, "--kind", "recipe",
         "--who", "north", "--timestamp", early]
    )
    assert code == 0, err
    code, _, err = _run(
        ["recipe", "register", "--store", str(store), "--hash", ambi, "--kind", "ambiguity",
         "--who", "north", "--timestamp", early]
    )
    assert code == 0, err
    code, entry, err = _run(
        [
            "try",
            "log",
            "--store",
            str(store),
            "--ledger",
            "main",
            "--who",
            "north",
            "--recipe-hash",
            recipe,
            "--ambiguity-hash",
            ambi,
            "--data-hash",
            data_hash,
            "--prereg",
            str(prereg),
        ]
    )
    assert code == 0 and entry["try_id"] == "T1", err
    code, v, err = _run(["try", "verify", "--store", str(store), "--ledger", "main"])
    assert code == 0 and v["ok"] is True and v["n"] == 1

    north = tmp_path / "north.json"
    south = tmp_path / "south.json"
    table = {
        "harness": "north",
        "pick": "C2",
        "calls": [{"candidate": "C2", "bar": "precision", "set": "practice", "N": 200, "verdict": "pass"}],
    }
    north.write_text(json.dumps(table) + "\n", encoding="utf-8")
    south_table = dict(table, harness="south")
    south.write_text(json.dumps(south_table) + "\n", encoding="utf-8")

    code, _, err = _run(
        ["escrow", "init", "--store", str(store), "--session", "run1", "--harnesses", "north,south", "--prereg-hash", prereg_hash]
    )
    assert code == 0
    code, _, err = _run(["escrow", "commit", "--store", str(store), "--session", "run1", "--harness", "north", "--table", str(north)])
    assert code == 0
    code, _, err = _run(["escrow", "reveal", "--store", str(store), "--session", "run1", "--harness", "north", "--table", str(north)])
    assert code == 1
    assert "refuse reveal" in err
    code, _, err = _run(["escrow", "commit", "--store", str(store), "--session", "run1", "--harness", "south", "--table", str(south)])
    assert code == 0
    code, _, err = _run(["escrow", "reveal", "--store", str(store), "--session", "run1", "--harness", "north", "--table", str(north)])
    assert code == 0

    code, report, err = _run(["diff", str(north), str(south)])
    assert code == 0
    assert report["agreed_pick"] == "C2"
    assert report["n_agree"] == 1

    code, bound, err = _run(["stats", "exact-upper", "-k", "2", "-n", "80", "--conf", "0.95"])
    assert code == 0
    assert 0.0 < bound["exact_upper"] < 1.0
    code, boot, err = _run(["stats", "bootstrap", "--errors", "0,1,0,1", "--dens", "10,10,10,10", "--seed", "7", "--reps", "200"])
    assert code == 0
    assert boot["seed"] == 7
    assert "upper" in boot

    # Tamper the frozen claims after making it writable already... freeze was made writable
    # above so verify should still pass unless we change a file. Change it:
    (prereg / "claims.md").write_text("changed\n", encoding="utf-8")
    code, _, err = _run(["verify", str(prereg)])
    assert code == 1
    assert "hash mismatch" in err


def test_cli_help_and_version():
    import pytest

    with pytest.raises(SystemExit) as exc:
        main(["--help"])
    assert exc.value.code == 0
    with pytest.raises(SystemExit) as exc:
        main(["--version"])
    assert exc.value.code == 0
