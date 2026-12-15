"""Command-line interface for preregkit."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from . import __version__
from .diff import DiffError, diff_tables
from .escrow import Escrow, EscrowError
from .freeze import FreezeError, freeze_dir, verify_dir
from .ledger import LedgerError, TryLedger
from .paths import init_store
from .stats import StatsError, check_rate_limit, clustered_bootstrap_upper, exact_upper
from .unlock import SealStore, UnlockError


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    handler = getattr(args, "handler", None)
    if handler is None:
        parser.print_help()
        return 2
    try:
        result = handler(args)
    except (FreezeError, LedgerError, UnlockError, EscrowError, DiffError, StatsError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    if result is not None:
        if getattr(args, "json", False) or isinstance(result, (dict, list)):
            print(json.dumps(result, indent=2, sort_keys=True, default=str))
        else:
            print(result)
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="preregkit",
        description=(
            "Freeze a preregistration, log every try, gate sealed data, "
            "escrow blind harness tables, diff the calls, and check error limits."
        ),
    )
    parser.add_argument("--version", action="version", version=f"preregkit {__version__}")
    sub = parser.add_subparsers(dest="command")

    p_init = sub.add_parser("init", help="create a store directory (freezes, ledgers, seals, escrow)")
    p_init.add_argument("store", type=Path)
    p_init.set_defaults(handler=_cmd_init)

    p_freeze = sub.add_parser("freeze", help="hash a prereg folder into FROZEN.sha256 and make it read-only")
    p_freeze.add_argument("folder", type=Path)
    p_freeze.add_argument("--register", type=Path, default=None, help="store to register this freeze in")
    p_freeze.add_argument("--no-readonly", action="store_true", help="write the manifest but leave the folder writable")
    p_freeze.add_argument("--json", action="store_true")
    p_freeze.set_defaults(handler=_cmd_freeze)

    p_verify = sub.add_parser("verify", help="re-check a frozen prereg folder against its manifest")
    p_verify.add_argument("folder", type=Path)
    p_verify.add_argument("--manifest", type=Path, default=None)
    p_verify.add_argument("--json", action="store_true")
    p_verify.set_defaults(handler=_cmd_verify)

    p_try = sub.add_parser("try", help="append-only, hash-chained try ledger")
    try_sub = p_try.add_subparsers(dest="try_command", required=True)

    p_try_log = try_sub.add_parser("log", help="append one scored try")
    _add_ledger_args(p_try_log)
    p_try_log.add_argument("--who", required=True)
    p_try_log.add_argument("--recipe-hash", required=True)
    p_try_log.add_argument("--data-hash", required=True, help="unlock / data-set hash used for this try")
    p_try_log.add_argument("--prereg", type=Path, default=None, help="frozen prereg folder (verified)")
    p_try_log.add_argument("--prereg-hash", default=None, help="frozen prereg hash (must be registered if --store is set)")
    p_try_log.add_argument("--note", default="")
    p_try_log.add_argument("--try-id", default=None)
    p_try_log.add_argument("--id-prefix", default=None)
    p_try_log.add_argument("--json", action="store_true")
    p_try_log.set_defaults(handler=_cmd_try_log)

    p_try_verify = try_sub.add_parser("verify", help="re-check a ledger's hash chain")
    _add_ledger_args(p_try_verify)
    p_try_verify.add_argument("--json", action="store_true")
    p_try_verify.set_defaults(handler=_cmd_try_verify)

    p_try_show = try_sub.add_parser("show", help="print ledger entries")
    _add_ledger_args(p_try_show)
    p_try_show.add_argument("--json", action="store_true")
    p_try_show.set_defaults(handler=_cmd_try_show)

    p_unlock = sub.add_parser("unlock", help="gate sealed data sets behind a frozen prereg hash")
    unlock_sub = p_unlock.add_subparsers(dest="unlock_command", required=True)

    p_seal = unlock_sub.add_parser("seal", help="seal a file or folder, bound to a prereg hash")
    p_seal.add_argument("--store", type=Path, required=True)
    p_seal.add_argument("--name", required=True)
    p_seal.add_argument("--data", type=Path, required=True)
    p_seal.add_argument("--prereg", type=Path, default=None)
    p_seal.add_argument("--prereg-hash", default=None)
    p_seal.add_argument("--one-shot", action="store_true", help="record the first opening and refuse a second")
    p_seal.add_argument("--json", action="store_true")
    p_seal.set_defaults(handler=_cmd_unlock_seal)

    p_open = unlock_sub.add_parser("open", help="open a sealed set by presenting the bound prereg hash")
    p_open.add_argument("--store", type=Path, required=True)
    p_open.add_argument("--name", required=True)
    p_open.add_argument("--prereg", type=Path, default=None)
    p_open.add_argument("--prereg-hash", default=None)
    p_open.add_argument("--dest", type=Path, default=None, help="copy the payload here")
    p_open.add_argument("--who", default="")
    p_open.add_argument("--json", action="store_true")
    p_open.set_defaults(handler=_cmd_unlock_open)

    p_ustatus = unlock_sub.add_parser("status", help="show seal metadata and openings")
    p_ustatus.add_argument("--store", type=Path, required=True)
    p_ustatus.add_argument("--name", default=None)
    p_ustatus.add_argument("--json", action="store_true")
    p_ustatus.set_defaults(handler=_cmd_unlock_status)

    p_escrow = sub.add_parser("escrow", help="commit table hashes first; reveal only after every harness has committed")
    escrow_sub = p_escrow.add_subparsers(dest="escrow_command", required=True)

    p_einit = escrow_sub.add_parser("init", help="start an escrow session")
    _add_escrow_loc(p_einit)
    p_einit.add_argument("--harnesses", required=True, help="comma-separated harness names")
    p_einit.add_argument("--prereg-hash", default=None)
    p_einit.add_argument("--json", action="store_true")
    p_einit.set_defaults(handler=_cmd_escrow_init)

    p_ecommit = escrow_sub.add_parser("commit", help="submit the hash of a results table")
    _add_escrow_loc(p_ecommit)
    p_ecommit.add_argument("--harness", required=True)
    p_ecommit.add_argument("--table", type=Path, required=True)
    p_ecommit.add_argument("--who", default="")
    p_ecommit.add_argument("--json", action="store_true")
    p_ecommit.set_defaults(handler=_cmd_escrow_commit)

    p_ereveal = escrow_sub.add_parser("reveal", help="reveal a table after every harness has committed")
    _add_escrow_loc(p_ereveal)
    p_ereveal.add_argument("--harness", required=True)
    p_ereveal.add_argument("--table", type=Path, required=True)
    p_ereveal.add_argument("--who", default="")
    p_ereveal.add_argument("--json", action="store_true")
    p_ereveal.set_defaults(handler=_cmd_escrow_reveal)

    p_estatus = escrow_sub.add_parser("status", help="show commit and reveal state")
    _add_escrow_loc(p_estatus)
    p_estatus.add_argument("--json", action="store_true")
    p_estatus.set_defaults(handler=_cmd_escrow_status)

    p_diff = sub.add_parser("diff", help="compare harness tables call-by-call; name a pick only if all agree")
    p_diff.add_argument("tables", nargs="+", type=Path)
    p_diff.add_argument("--keys", default="candidate,bar,set,N", help="comma-separated key fields")
    p_diff.add_argument("--verdict", default="verdict", help="verdict field name")
    p_diff.add_argument("--names", default=None, help="comma-separated harness names")
    p_diff.add_argument("--json", action="store_true")
    p_diff.set_defaults(handler=_cmd_diff)

    p_stats = sub.add_parser("stats", help="exact binomial upper bound and clustered bootstrap")
    stats_sub = p_stats.add_subparsers(dest="stats_command", required=True)

    p_exact = stats_sub.add_parser("exact-upper", help="one-sided Clopper-Pearson upper bound")
    p_exact.add_argument("-k", type=int, required=True, help="error count")
    p_exact.add_argument("-n", type=int, required=True, help="denominator")
    p_exact.add_argument("--conf", type=float, default=0.95)
    p_exact.add_argument("--json", action="store_true")
    p_exact.set_defaults(handler=_cmd_exact_upper)

    p_boot = stats_sub.add_parser("bootstrap", help="clustered bootstrap upper bound")
    p_boot.add_argument("--errors", required=True, help="comma-separated per-cluster error counts")
    p_boot.add_argument("--dens", required=True, help="comma-separated per-cluster denominators")
    p_boot.add_argument("--seed", type=int, default=7)
    p_boot.add_argument("--reps", type=int, default=10_000)
    p_boot.add_argument("--percentile", type=float, default=95.0)
    p_boot.add_argument("--json", action="store_true")
    p_boot.set_defaults(handler=_cmd_bootstrap)

    p_check = stats_sub.add_parser("check-limit", help="exact bound AND bootstrap must both be <= a limit")
    p_check.add_argument("--errors", required=True)
    p_check.add_argument("--dens", required=True)
    p_check.add_argument("--limit", type=float, required=True)
    p_check.add_argument("--conf", type=float, default=0.95)
    p_check.add_argument("--seed", type=int, default=7)
    p_check.add_argument("--reps", type=int, default=10_000)
    p_check.add_argument("--json", action="store_true")
    p_check.set_defaults(handler=_cmd_check_limit)

    return parser


def _add_ledger_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--store", type=Path, default=None, help="store directory that holds ledgers/")
    parser.add_argument("--ledger", required=True, help="ledger name (if --store) or path to a .jsonl file")


def _add_escrow_loc(parser: argparse.ArgumentParser) -> None:
    loc = parser.add_mutually_exclusive_group(required=True)
    loc.add_argument("--dir", type=Path, dest="escrow_dir", help="escrow session directory")
    loc.add_argument("--store", type=Path, help="store directory; also pass --session")
    parser.add_argument("--session", default=None, help="session name inside a store")


def _ledger_from_args(args: argparse.Namespace) -> TryLedger:
    if args.store is not None:
        return TryLedger.in_store(args.store, args.ledger)
    path = Path(args.ledger)
    return TryLedger(path, name=path.stem)


def _escrow_from_args(args: argparse.Namespace) -> Escrow:
    if args.store is not None:
        if not args.session:
            raise EscrowError("--session is required when using --store")
        return Escrow.in_store(args.store, args.session)
    return Escrow(args.escrow_dir)


def _cmd_init(args: argparse.Namespace) -> dict[str, Any]:
    path = init_store(args.store)
    return {"store": str(path)}


def _cmd_freeze(args: argparse.Namespace) -> dict[str, Any]:
    result = freeze_dir(args.folder, readonly=not args.no_readonly, register=args.register)
    return result.as_dict()


def _cmd_verify(args: argparse.Namespace) -> dict[str, Any]:
    result = verify_dir(args.folder, manifest=args.manifest)
    out = result.as_dict()
    out["ok"] = True
    return out


def _cmd_try_log(args: argparse.Namespace) -> dict[str, Any]:
    ledger = _ledger_from_args(args)
    entry = ledger.append(
        who=args.who,
        recipe_hash=args.recipe_hash,
        data_hash=args.data_hash,
        prereg_hash=args.prereg_hash,
        prereg=args.prereg,
        store=args.store,
        note=args.note,
        try_id=args.try_id,
        id_prefix=args.id_prefix,
    )
    return entry.to_dict()


def _cmd_try_verify(args: argparse.Namespace) -> dict[str, Any]:
    ledger = _ledger_from_args(args)
    entries = ledger.verify()
    return {"ok": True, "ledger": ledger.name, "path": str(ledger.path), "n": len(entries)}


def _cmd_try_show(args: argparse.Namespace) -> dict[str, Any]:
    ledger = _ledger_from_args(args)
    entries = ledger.verify()
    return {"ledger": ledger.name, "path": str(ledger.path), "entries": [e.to_dict() for e in entries]}


def _cmd_unlock_seal(args: argparse.Namespace) -> dict[str, Any]:
    store = SealStore(args.store)
    info = store.seal(
        args.name,
        args.data,
        prereg_hash=args.prereg_hash,
        prereg=args.prereg,
        one_shot=args.one_shot,
    )
    return info.as_dict()


def _cmd_unlock_open(args: argparse.Namespace) -> dict[str, Any]:
    store = SealStore(args.store)
    path = store.open(
        args.name,
        prereg_hash=args.prereg_hash,
        prereg=args.prereg,
        dest=args.dest,
        who=args.who,
    )
    return {"name": args.name, "path": str(path)}


def _cmd_unlock_status(args: argparse.Namespace) -> dict[str, Any]:
    store = SealStore(args.store)
    info = store.status(args.name)
    if isinstance(info, list):
        return {"seals": [item.as_dict() for item in info]}
    return info.as_dict()


def _cmd_escrow_init(args: argparse.Namespace) -> dict[str, Any]:
    escrow = _escrow_from_args(args)
    names = [n.strip() for n in args.harnesses.split(",") if n.strip()]
    status = escrow.init(names, prereg_hash=args.prereg_hash, session=args.session)
    return status.as_dict()


def _cmd_escrow_commit(args: argparse.Namespace) -> dict[str, Any]:
    return _escrow_from_args(args).commit(args.harness, args.table, who=args.who)


def _cmd_escrow_reveal(args: argparse.Namespace) -> dict[str, Any]:
    return _escrow_from_args(args).reveal(args.harness, args.table, who=args.who)


def _cmd_escrow_status(args: argparse.Namespace) -> dict[str, Any]:
    return _escrow_from_args(args).status().as_dict()


def _cmd_diff(args: argparse.Namespace) -> dict[str, Any]:
    keys = [k.strip() for k in args.keys.split(",") if k.strip()]
    names = [n.strip() for n in args.names.split(",")] if args.names else None
    result = diff_tables(list(args.tables), keys=keys, verdict_field=args.verdict, names=names)
    if not args.json:
        # Always print JSON for this structured report; --json is accepted for consistency.
        pass
    return result


def _parse_int_list(text: str) -> list[int]:
    return [int(part.strip()) for part in text.split(",") if part.strip() != ""]


def _cmd_exact_upper(args: argparse.Namespace) -> dict[str, Any]:
    value = exact_upper(args.k, args.n, conf=args.conf)
    return {"k": args.k, "n": args.n, "conf": args.conf, "exact_upper": value}


def _cmd_bootstrap(args: argparse.Namespace) -> dict[str, Any]:
    return clustered_bootstrap_upper(
        _parse_int_list(args.errors),
        _parse_int_list(args.dens),
        seed=args.seed,
        reps=args.reps,
        percentile=args.percentile,
    )


def _cmd_check_limit(args: argparse.Namespace) -> dict[str, Any]:
    return check_rate_limit(
        _parse_int_list(args.errors),
        _parse_int_list(args.dens),
        args.limit,
        conf=args.conf,
        seed=args.seed,
        reps=args.reps,
    )
