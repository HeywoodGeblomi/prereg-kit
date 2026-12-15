# preregkit

A small Python kit for evaluation discipline: freeze a preregistration,
log every scored try, gate sealed data, escrow blind harness results,
diff the calls, and check error limits.

It is meant for any team that wants those steps to be a tool instead of a
group habit, including AI-agent teams running evals. The kit is local,
dependency-light (Python stdlib; NumPy and SciPy are optional), and
pip-installable. It is not a cryptographic enclave. It records hashes,
refuses out-of-order steps, and makes a frozen tree read-only. Anyone
with write access to the disk can still bypass it; the point is an
auditable log of what was supposed to happen.

## Install

```bash
pip install -e .
# optional, for SciPy's beta quantile and a NumPy-backed bootstrap
pip install -e ".[stats]"
# development
pip install -e ".[dev]"
```

The CLI is `preregkit` (also `python -m preregkit`).

## Commands

| Command | What it does |
| --- | --- |
| `preregkit init STORE` | Create a store for registered freezes, ledgers, seals, and escrow. |
| `preregkit freeze FOLDER` | Hash the folder into `FROZEN.sha256` and make the tree read-only. |
| `preregkit verify FOLDER` | Re-hash the folder and require an exact match to the manifest. |
| `preregkit try log` | Append one try to a hash-chained, append-only ledger. |
| `preregkit try verify` | Re-check a ledger's hash chain. |
| `preregkit unlock seal` | Copy a data set behind a seal bound to a frozen prereg hash. |
| `preregkit unlock open` | Open a seal only when the bound prereg hash is presented. |
| `preregkit escrow init / commit / reveal` | Commit table hashes first; refuse a reveal until every harness has committed. |
| `preregkit diff TABLE...` | Compare tables call-by-call. Name a pick only if every harness agrees. |
| `preregkit stats exact-upper` | One-sided Clopper-Pearson upper bound. |
| `preregkit stats bootstrap` | Clustered bootstrap upper bound (`default_rng` seed configurable). |
| `preregkit stats check-limit` | Pass only if the exact bound *and* the bootstrap are both under a limit. |

`--json` is accepted on the reporting commands. Exit status is `0` on
success, `1` on a discipline failure (bad hash, early reveal, broken
chain, …), and `2` on a usage error.

## Concepts

**Freeze.** A prereg folder holds the claims, bars, limits, and the
candidate list. `freeze` writes a GNU `sha256sum`-style `FROZEN.sha256`
and, by default, clears write bits on the tree. The *prereg hash* is the
SHA-256 of that manifest file. `verify` re-computes every file hash.

**Try log.** Each scored try is one JSON line: who, recipe hash, data
unlock hash, prereg hash, timestamp, and a hash chain (`prev_hash` /
`entry_hash`). A try is refused unless it points at a verified frozen
folder or a prereg hash already registered in a store. Separate ledgers
are allowed (`main`, `exploratory`, …) so exploratory work does not
share a sequence with the main count. `try verify` walks the chain.

**Unlock.** Scoring code must present the frozen prereg's hash to read a
sealed set. A one-shot holdout records its single opening and refuses a
second. The payload hash is checked on every open.

**Escrow.** Each harness first commits the hash of its results table.
`reveal` is refused until every expected harness has committed, and the
revealed file must match the committed hash.

**Diff.** Tables are compared on key fields (default
`candidate, bar, set, N`) and a verdict field. The report counts
agreements and lists every disagreement. A pick is named only when every
harness names the same non-empty pick; otherwise the pick is `null`.

**Limits.** `exact_upper(k, n, conf=0.95)` is the one-sided exact
(Clopper-Pearson) upper bound: the `conf` quantile of Beta(`k+1`, `n-k`).
`clustered_bootstrap_upper` resamples clusters with a fresh
`numpy.random.default_rng(seed)` when NumPy is installed: 10,000
replicates by default, zero-denominator replicates dropped, upper = the
95th percentile (linear). The seed is configurable. Without NumPy a
deterministic standard-library engine is used; it is not bit-identical
to PCG64.

## Worked example (synthetic data only)

The script at `examples/synthetic_eval/run_example.py` runs the same
story end-to-end. It uses a toy two-harness evaluation of four
spam-filter candidates on two synthetic mailboxes (a reusable practice
set and a one-shot holdout), two bars, and two sample sizes. Nothing in
the example is from a real evaluation: the prereg text, the scores, and
the hashes are all generated locally.

```bash
pip install -e .
python examples/synthetic_eval/run_example.py
```

What the script does:

1. Write a prereg folder (`claims.md`, `bars.md`, `limits.md`, `candidates.md`)
   and freeze it. The printed prereg hash is the SHA-256 of `FROZEN.sha256`.
2. Register that freeze in a store. Seal the practice set (may be opened
   more than once) and the holdout (one-shot) against that hash.
3. Open the practice set by presenting the prereg hash, and write two
   synthetic harness tables. Log the scoring pass on the `main` ledger
   (and show that an `exploratory` ledger is a separate chain).
4. Start an escrow session for harnesses `north` and `south`. A reveal
   before the second commit is refused. After both hashes are committed,
   both tables are revealed.
5. Diff the tables. All 16 calls agree, so the pick `C2` is named. A
   second pair of tables that disagree on one call reports that
   disagreement and names no pick.
6. Compute the exact upper bound for 2 errors in 80 trials, and a
   clustered bootstrap on a short synthetic error vector, both at the
   default seed.
7. Open the holdout once with the same prereg hash, then show that a
   second open is refused.

You can also walk the same steps by hand with the CLI; the script prints
each equivalent command before it runs the library call.

## Python API

```python
from preregkit import (
    freeze_dir, verify_dir,
    TryLedger, SealStore, Escrow, diff_tables,
    exact_upper, clustered_bootstrap_upper, check_rate_limit,
)

result = freeze_dir("prereg", register="store")
verify_dir("prereg")

ledger = TryLedger.in_store("store", "main")
ledger.append(
    who="north",
    recipe_hash=recipe,
    data_hash=data,
    prereg="prereg",
    store="store",
)

store = SealStore("store")
store.seal("holdout", "data/holdout", prereg="prereg", one_shot=True)
payload = store.open("holdout", prereg_hash=result.prereg_hash)

escrow = Escrow.in_store("store", "run1")
escrow.init(["north", "south"], prereg_hash=result.prereg_hash)
escrow.commit("north", "north.json")
escrow.commit("south", "south.json")
escrow.reveal("north", "north.json")

report = diff_tables(["north.json", "south.json"])
bound = exact_upper(2, 80, conf=0.95)
boot = clustered_bootstrap_upper([0, 1, 0, 1], [10, 10, 10, 10], seed=7)
```

## Tests

```bash
pip install -e ".[dev]"
pytest
```

## License

MIT. See `LICENSE`. Copyright (c) 2026 Heywood Geblomi.
