# preregkit

A small Python kit for evaluation discipline: freeze a preregistration,
log every scored try, gate sealed data, escrow blind harness results,
diff the calls, and check error limits.

It is meant for any team that wants those steps to be a tool instead of a
group habit, including AI-agent teams running evals. The kit is local,
dependency-light (Python stdlib; NumPy and SciPy are optional, and
required for `--strict` / `strict=True`), and pip-installable. It is not
a cryptographic enclave. It records hashes, refuses out-of-order steps,
and makes a frozen tree read-only. Anyone with write access to the disk
can still bypass it; the point is an auditable log of what was supposed
to happen.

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
| `preregkit init STORE [--approver NAME]` | Create a store; optionally set the human approver. |
| `preregkit config --store STORE --approver NAME` | Set the only name that may record an approval (agents cannot approve). |
| `preregkit freeze FOLDER` | Hash the folder into `FROZEN.sha256` and make the tree read-only. |
| `preregkit verify FOLDER` | Re-hash the folder and require an exact match to the manifest. Also `--store` to verify errata. |
| `preregkit recipe register` | Register a recipe or ambiguity hash *before* scoring. |
| `preregkit try log` | Append one try to a hash-chained, append-only ledger. |
| `preregkit try verify` | Re-check a ledger's hash chain. |
| `preregkit unlock seal` | Copy a data set behind a seal bound to a frozen prereg hash. |
| `preregkit unlock open` | Open a seal only when the bound prereg hash is presented. |
| `preregkit escrow init / commit / reveal` | Commit table hashes first (with a `blind` flag); refuse a reveal until every harness has committed. |
| `preregkit diff TABLE...` | Compare tables call-by-call. Name a pick only after zero disagreements *and* a frozen selection rule. |
| `preregkit erratum add / verify` | Record a versioned correction that references an original; never edits the old entry. |
| `preregkit publish log` | Append a local publish record (does not post or push). |
| `preregkit stats exact-upper` | One-sided Clopper-Pearson upper bound. |
| `preregkit stats bootstrap` | Clustered bootstrap upper bound (`default_rng` seed configurable). |
| `preregkit stats check-limit` | Rate rule (exact + bootstrap) or count rule (L4-style). |
| `preregkit stats cutoff` / `flagged` | Lowest cutoff with normal flag rate `<= limit`; `flagged` iff `score > c`. |

`--json` is accepted on the reporting commands. `--strict` on the stats
commands requires NumPy and SciPy. Exit status is `0` on success, `1` on
a discipline failure, and `2` on a usage error.

## Concepts

**Freeze.** A prereg folder holds the claims, bars, limits, and the
candidate list. `freeze` writes a GNU `sha256sum`-style `FROZEN.sha256`
and, by default, clears write bits on the tree. The *prereg hash* is the
SHA-256 of that manifest file. `verify` re-computes every file hash.

**Recipe before score.** Register the recipe hash *and* the ambiguity
hash (`preregkit recipe register --kind recipe|ambiguity`) before
scoring real data. A scored try is refused unless both hashes were
registered earlier than the try's timestamp. After-the-fact logs
(`--after-the-fact`) are still written, but they carry
`ran_before_registration`. Opening a set `for_scoring` (and every
one-shot open) uses the same gate.

**Try log.** Each try is one JSON line: who, recipe hash, ambiguity
hash, data unlock hash, prereg hash, timestamp, optional approval, and a
hash chain (`prev_hash` / `entry_hash`). A try is refused unless it
points at a verified frozen folder or a prereg hash already registered
in a store. Separate ledgers are allowed (`main`, `exploratory`, …).

**Unlock.** Scoring code must present the frozen prereg's hash to read a
sealed set. A one-shot holdout also needs a recorded approval from the
configured approver, plus that freeze hash. The payload integrity check
runs *before* the opening is recorded, so a failed check does not burn
the shot. A second open is then refused.

**Approval.** Tries, unlocks, and publish records may carry an
`approval` object: the approver's quoted words stored verbatim, a source
message reference, and a timestamp. The `approver` name must match the
store's configured approver exactly; any other name is refused (agents
cannot approve).

Limitation: the kit records what whoever runs it enters. It cannot prove
who actually approved. Verify an approval by checking the stored quote,
timestamp, and source reference against the original conversation.

**Escrow.** Each harness first commits the hash of its results table,
with `blind=true/false` and a free-text `reason` (required when not
blind, e.g. "saw another harness's results before locking"). `reveal` is
refused until every expected harness has committed, and the revealed
file must match the committed hash.

**Diff.** Tables are compared on key fields (default
`candidate, bar, set, N`) and a verdict field. A pick is named only when
there are **zero** disagreements across all calls *and* a frozen
selection rule accepts a winner (`unanimous` or `qualify_and_rank`).
Agreement of the tables' `pick` fields alone is not enough: if both
harnesses write `C2` but one call mismatches, the pick is `null`.
Non-blind harnesses are listed with their reasons and do not count
toward the `independent_agreement` total; they still count toward
overall disagreements and therefore toward whether a pick may be named.

**Errata.** `erratum add` appends a new versioned entry that references
an original ledger try or frozen-folder hash. Old entries are never
edited or deleted. `erratum verify` fails if an original or an old
erratum line has changed.

**Limits.** `exact_upper(k, n, conf=0.95)` is the one-sided exact
(Clopper-Pearson) upper bound: the `conf` quantile of Beta(`k+1`, `n-k`).
`check_rate_limit(..., rule="rate")` requires that bound *and* every
required clustered bootstrap to be `<= limit`.
`check_rate_limit(..., rule="count", max_count=0)` is an L4-style count
rule: pass if `n > 0` and `k <= max_count`; the exact bound is
report-only. A perfect 0/414 row with `max_count=0` therefore passes;
`n == 0` fails.

`clustered_bootstrap_upper` resamples clusters with a fresh
`numpy.random.default_rng(seed)` when NumPy is installed: 10,000
replicates by default, zero-denominator replicates dropped, upper = the
95th percentile (linear). Pass `cluster_ids` to pin the order: **sorted
string ids**, including clusters with a zero denominator (a different
order with the same seed would change the upper bound). A `seed_spec`
plus a `(set, candidate, N, limit, cluster_unit)` tuple builds a fresh
RNG for that combination; an integer spec (the default, `7`) uses the
same base seed each time, still with a new generator per call. When
`require_patient_and_record=True`, both the patient-clustered and the
record-clustered bootstrap must pass alongside the exact bound.

Without NumPy or SciPy a deterministic standard-library engine is used;
it is not bit-identical to PCG64, and those results are marked
`fallback=True`. `strict=True` (CLI `--strict`) requires NumPy and
SciPy and refuses a fallback.

**Flag rule.** A window is flagged iff `score > c`; ties at the cutoff
stay unflagged. `lowest_cutoff(normal_scores, limit)` returns the lowest
`c` whose normal-window flag rate is `<= limit` (the 5% / 1% operating
points).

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
3. Register the recipe and ambiguity hashes, open the practice set, write
   two synthetic harness tables, and log the scoring pass on the `main`
   ledger (and show that an `exploratory` ledger is a separate chain).
4. Start an escrow session for harnesses `north` and `south`. A reveal
   before the second commit is refused. After both hashes are committed,
   both tables are revealed.
5. Diff the tables. All 16 calls agree, so the pick `C2` is named. A
   second pair that disagrees on one call names no pick — including the
   case where both tables still write `pick: C2`.
6. Compute the exact upper bound for 2 errors in 80 trials, and a
   clustered bootstrap on a short synthetic error vector, both at the
   default seed.
7. Open the holdout once with the freeze hash, a recorded approval from
   the configured approver, and the pre-registered recipe and ambiguity
   hashes, then show that a second open is refused.

You can also walk the same steps by hand with the CLI; the script prints
each equivalent command before it runs the library call.

## Python API

```python
from preregkit import (
    freeze_dir, verify_dir,
    TryLedger, SealStore, Escrow, RecipeRegistry, ErrataLog,
    diff_tables, exact_upper, clustered_bootstrap_upper, check_rate_limit,
    make_approval, set_approver, is_flagged, lowest_cutoff,
)

result = freeze_dir("prereg", register="store")
set_approver("store", "Blam")
RecipeRegistry("store").register(recipe, who="north", kind="recipe")
RecipeRegistry("store").register(ambiguity, who="north", kind="ambiguity")

ledger = TryLedger.in_store("store", "main")
ledger.append(
    who="north",
    recipe_hash=recipe,
    ambiguity_hash=ambiguity,
    data_hash=data,
    prereg="prereg",
    store="store",
)

store = SealStore("store")
store.seal("holdout", "data/holdout", prereg="prereg", one_shot=True)
approval = make_approval("store", approver="Blam", quote="Go.", source="chat:1")
payload = store.open(
    "holdout",
    prereg_hash=result.prereg_hash,
    approval=approval,
    recipe_hash=recipe,
    ambiguity_hash=ambiguity,
)

report = diff_tables(["north.json", "south.json"])
bound = exact_upper(2, 80, conf=0.95)
count = check_rate_limit([0] * 414, [1] * 414, 0, rule="count", max_count=0)
```

## Tests

```bash
pip install -e ".[dev]"
pytest
```

## Changelog

### 0.2.0

Discipline additions, plus fixes from Tater's read-only review of
commit `4b87701`.
Credit to Tater for pinning these against the v3/v4 evaluation practice:

1. **Count-rule limits.** `check_rate_limit(..., rule="count")` passes on
   `k <= max_count` with `n > 0`; the exact bound is report-only. A
   0/414 row with `max_count=0` passes (a rate-rule check against limit
   0 would have failed).
2. **Patient and record cluster bootstraps.** Both can be required, each
   with a fresh RNG seeded per `(set, candidate, N, limit, cluster_unit)`.
3. **Diff pick bug.** A pick is named only after *zero* disagreements
   across all calls *and* a frozen selection rule. If both harnesses
   write `pick: C2` but one call mismatches, the pick is `null`.
4. **One-shot holdout.** Opening requires a recorded approval from the
   configured approver plus the freeze hash. The payload integrity check
   runs before writing `OPENINGS.jsonl`, so a failed check does not burn
   the shot. An existing `dest` is also refused before the opening is
   recorded (v0.2.1; before that it burned the shot).
5. **Recipe and ambiguity hashes before scoring.** Scoring is blocked
   unless both hashes were registered earlier. After-the-fact logs are
   still allowed, flagged `ran_before_registration`.
6. **Flag rule.** Flagged iff `score > c` (ties unflagged);
   `lowest_cutoff` finds the lowest `c` with a normal-window flag rate
   `<= limit`.
7. **Pinned cluster order.** Integer ids sort numerically (1, 2, 10);
   string ids sort as strings ("1", "10", "2"), so zero-pad them for
   numeric order; a mix is rejected. Zero-denominator clusters are kept.
   Documented on `sort_clusters`. (v0.2.1: integer ids used to sort as
   strings.)
8. **Fallback vs strict.** Results computed without NumPy/SciPy are
   marked `fallback=True`. `strict=True` requires NumPy and SciPy.

Also in this version: per-harness `blind` flags in escrow/diff (non-blind
harnesses are listed and excluded from `independent_agreement`),
versioned `erratum` entries, and an `approval` record (verbatim quote,
source, timestamp) that only the configured human approver can attach to
tries, unlocks, and publish records.

## License

MIT. See `LICENSE`. Copyright (c) 2026 Heywood Geblomi.
