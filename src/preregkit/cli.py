"""Command-line interface for preregkit."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from . import __version__
from .approval import ApprovalError, optional_approval, set_approver
from .diff import DiffError, diff_tables
from .errata import ErrataLog, ErratumError
from .escrow import Escrow, EscrowError
from .freeze import FreezeError, freeze_dir, verify_dir
from .ledger import LedgerError, TryLedger
from .paths import init_store
from .publish import PublishError, PublishLog
from .recipes import RecipeError, RecipeRegistry
from .stats import (
    StatsError,
    check_rate_limit,
    clustered_bootstrap_upper,
    exact_upper_report,
    is_flagged,
    lowest_cutoff,
)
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
    except (
        FreezeError,
        LedgerError,
        UnlockError,
        EscrowError,
        DiffError,
        StatsError,
        ApprovalError,
        ErratumError,
        RecipeError,
        PublishError,
        ValueError,
    ) as exc:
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
    p_init.add_argument("--approver", default=None, help="configured human approver; agents cannot approve")
    p_init.set_defaults(handler=_cmd_init)

    p_config = sub.add_parser("config", help="set store configuration (currently the approver name)")
    p_config.add_argument("--store", type=Path, required=True)
    p_config.add_argument("--approver", required=True)
    p_config.add_argument("--json", action="store_true")
    p_config.set_defaults(handler=_cmd_config)

    p_freeze = sub.add_parser("freeze", help="hash a prereg folder into FROZEN.sha256 and make it read-only")
    p_freeze.add_argument("folder", type=Path)
    p_freeze.add_argument("--register", type=Path, default=None, help="store to register this freeze in")
    p_freeze.add_argument("--no-readonly", action="store_true", help="write the manifest but leave the folder writable")
    p_freeze.add_argument("--json", action="store_true")
    p_freeze.set_defaults(handler=_cmd_freeze)

    p_verify = sub.add_parser("verify", help="re-check a frozen prereg folder against its manifest")
    p_verify.add_argument("folder", type=Path, nargs="?")
    p_verify.add_argument("--manifest", type=Path, default=None)
    p_verify.add_argument("--store", type=Path, default=None, help="also verify errata and ledgers in this store")
    p_verify.add_argument("--json", action="store_true")
    p_verify.set_defaults(handler=_cmd_verify)

    p_try = sub.add_parser("try", help="append-only, hash-chained try ledger")
    try_sub = p_try.add_subparsers(dest="try_command", required=True)

    p_try_log = try_sub.add_parser("log", help="append one scored try")
    _add_ledger_args(p_try_log)
    p_try_log.add_argument("--who", required=True)
    p_try_log.add_argument("--recipe-hash", required=True)
    p_try_log.add_argument("--ambiguity-hash", default=None)
    p_try_log.add_argument("--data-hash", required=True, help="unlock / data-set hash used for this try")
    p_try_log.add_argument("--prereg", type=Path, default=None, help="frozen prereg folder (verified)")
    p_try_log.add_argument("--prereg-hash", default=None, help="frozen prereg hash (must be registered if --store is set)")
    p_try_log.add_argument("--note", default="")
    p_try_log.add_argument("--try-id", default=None)
    p_try_log.add_argument("--id-prefix", default=None)
    p_try_log.add_argument("--after-the-fact", action="store_true", help="allow a late log; sets ran_before_registration if hashes were not pre-registered")
    _add_approval_args(p_try_log)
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

    p_recipe = sub.add_parser("recipe", help="register a recipe or ambiguity hash before scoring")
    recipe_sub = p_recipe.add_subparsers(dest="recipe_command", required=True)
    p_reg = recipe_sub.add_parser("register", help="register a recipe or ambiguity hash")
    p_reg.add_argument("--store", type=Path, required=True)
    p_reg.add_argument("--hash", dest="recipe_hash", required=True)
    p_reg.add_argument("--kind", choices=["recipe", "ambiguity"], default="recipe")
    p_reg.add_argument("--who", required=True)
    p_reg.add_argument("--note", default="")
    p_reg.add_argument("--timestamp", default=None)
    p_reg.add_argument("--json", action="store_true")
    p_reg.set_defaults(handler=_cmd_recipe_register)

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
    p_open.add_argument("--recipe-hash", default=None)
    p_open.add_argument("--ambiguity-hash", default=None)
    p_open.add_argument("--for-scoring", action="store_true")
    _add_approval_args(p_open)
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
    p_ecommit.add_argument("--blind", dest="blind", action="store_true", default=True)
    p_ecommit.add_argument("--not-blind", dest="blind", action="store_false")
    p_ecommit.add_argument("--reason", default="", help="required when --not-blind")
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
    p_diff.add_argument("--not-blind", action="append", default=[], help="harness that was not blind (repeatable)")
    p_diff.add_argument("--reason", default="", help="reason applied to all --not-blind harnesses")
    p_diff.add_argument("--selection-rule", default="unanimous", help="unanimous | qualify_and_rank")
    p_diff.add_argument("--store", type=Path, default=None)
    p_diff.add_argument("--session", default=None, help="escrow session to read blind flags from")
    p_diff.add_argument("--json", action="store_true")
    p_diff.set_defaults(handler=_cmd_diff)

    p_err = sub.add_parser("erratum", help="record a versioned correction; never edit the original")
    err_sub = p_err.add_subparsers(dest="erratum_command", required=True)
    p_eadd = err_sub.add_parser("add", help="append a new erratum referencing an original")
    p_eadd.add_argument("--store", type=Path, required=True)
    p_eadd.add_argument("--ref", required=True, help="try id, entry hash, or frozen prereg hash")
    p_eadd.add_argument("--ref-type", choices=["ledger", "freeze"], default=None)
    p_eadd.add_argument("--prereg", type=Path, default=None)
    p_eadd.add_argument("--ledger", default=None)
    p_eadd.add_argument("--text", required=True)
    p_eadd.add_argument("--who", default="")
    _add_approval_args(p_eadd)
    p_eadd.add_argument("--json", action="store_true")
    p_eadd.set_defaults(handler=_cmd_erratum_add)
    p_everify = err_sub.add_parser("verify", help="fail if an original or an old erratum changed")
    p_everify.add_argument("--store", type=Path, required=True)
    p_everify.add_argument("--json", action="store_true")
    p_everify.set_defaults(handler=_cmd_erratum_verify)

    p_pub = sub.add_parser("publish", help="append a local publish record (does not post or push)")
    pub_sub = p_pub.add_subparsers(dest="publish_command", required=True)
    p_plog = pub_sub.add_parser("log", help="record a publish intent or event")
    p_plog.add_argument("--store", type=Path, required=True)
    p_plog.add_argument("--what", required=True)
    p_plog.add_argument("--who", required=True)
    p_plog.add_argument("--destination", default="")
    p_plog.add_argument("--note", default="")
    _add_approval_args(p_plog)
    p_plog.add_argument("--json", action="store_true")
    p_plog.set_defaults(handler=_cmd_publish_log)

    p_stats = sub.add_parser("stats", help="exact binomial upper bound and clustered bootstrap")
    stats_sub = p_stats.add_subparsers(dest="stats_command", required=True)

    p_exact = stats_sub.add_parser("exact-upper", help="one-sided Clopper-Pearson upper bound")
    p_exact.add_argument("-k", type=int, required=True, help="error count")
    p_exact.add_argument("-n", type=int, required=True, help="denominator")
    p_exact.add_argument("--conf", type=float, default=0.95)
    p_exact.add_argument("--strict", action="store_true")
    p_exact.add_argument("--json", action="store_true")
    p_exact.set_defaults(handler=_cmd_exact_upper)

    p_boot = stats_sub.add_parser("bootstrap", help="clustered bootstrap upper bound")
    p_boot.add_argument("--errors", required=True, help="comma-separated per-cluster error counts")
    p_boot.add_argument("--dens", required=True, help="comma-separated per-cluster denominators")
    p_boot.add_argument("--cluster-ids", default=None, help="comma-separated ids; sorted as strings before resampling")
    p_boot.add_argument("--seed", type=int, default=None)
    p_boot.add_argument("--seed-spec", default=None)
    p_boot.add_argument("--set", dest="combo_set", default=None)
    p_boot.add_argument("--candidate", default=None)
    p_boot.add_argument("--N", dest="combo_N", default=None)
    p_boot.add_argument("--limit-name", default=None)
    p_boot.add_argument("--cluster-unit", default=None)
    p_boot.add_argument("--reps", type=int, default=10_000)
    p_boot.add_argument("--percentile", type=float, default=95.0)
    p_boot.add_argument("--strict", action="store_true")
    p_boot.add_argument("--json", action="store_true")
    p_boot.set_defaults(handler=_cmd_bootstrap)

    p_check = stats_sub.add_parser("check-limit", help="rate rule (exact+bootstrap) or count rule (L4-style)")
    p_check.add_argument("--errors", default=None)
    p_check.add_argument("--dens", default=None)
    p_check.add_argument("--limit", type=float, required=True)
    p_check.add_argument("--rule", choices=["rate", "count"], default="rate")
    p_check.add_argument("--max-count", type=int, default=None)
    p_check.add_argument("--conf", type=float, default=0.95)
    p_check.add_argument("--seed", type=int, default=None)
    p_check.add_argument("--seed-spec", default=None)
    p_check.add_argument("--reps", type=int, default=10_000)
    p_check.add_argument("--patient-errors", default=None)
    p_check.add_argument("--patient-dens", default=None)
    p_check.add_argument("--patient-ids", default=None)
    p_check.add_argument("--record-errors", default=None)
    p_check.add_argument("--record-dens", default=None)
    p_check.add_argument("--record-ids", default=None)
    p_check.add_argument("--require-patient-and-record", action="store_true")
    p_check.add_argument("--set", dest="combo_set", default=None)
    p_check.add_argument("--candidate", default=None)
    p_check.add_argument("--N", dest="combo_N", default=None)
    p_check.add_argument("--limit-name", default=None)
    p_check.add_argument("--strict", action="store_true")
    p_check.add_argument("--json", action="store_true")
    p_check.set_defaults(handler=_cmd_check_limit)

    p_cut = stats_sub.add_parser("cutoff", help="lowest cutoff with normal flag rate (score > c) <= limit")
    p_cut.add_argument("--scores", required=True, help="comma-separated normal-window scores")
    p_cut.add_argument("--limit", type=float, required=True)
    p_cut.add_argument("--json", action="store_true")
    p_cut.set_defaults(handler=_cmd_cutoff)

    p_flag = stats_sub.add_parser("flagged", help="whether a score is flagged (score > cutoff; ties unflagged)")
    p_flag.add_argument("--score", type=float, required=True)
    p_flag.add_argument("--cutoff", type=float, required=True)
    p_flag.add_argument("--json", action="store_true")
    p_flag.set_defaults(handler=_cmd_flagged)

    return parser


def _add_ledger_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--store", type=Path, default=None, help="store directory that holds ledgers/")
    parser.add_argument("--ledger", required=True, help="ledger name (if --store) or path to a .jsonl file")


def _add_escrow_loc(parser: argparse.ArgumentParser) -> None:
    loc = parser.add_mutually_exclusive_group(required=True)
    loc.add_argument("--dir", type=Path, dest="escrow_dir", help="escrow session directory")
    loc.add_argument("--store", type=Path, help="store directory; also pass --session")
    parser.add_argument("--session", default=None, help="session name inside a store")


def _add_approval_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--approver", default=None, help="must match the store's configured approver")
    parser.add_argument("--approval-quote", default=None, help="approver's words, stored verbatim")
    parser.add_argument("--approval-source", default=None, help="source message reference")
    parser.add_argument("--approval-time", default=None)


def _approval_from_args(args: argparse.Namespace, store: Path | None) -> dict[str, Any] | None:
    return optional_approval(
        store,
        approver=getattr(args, "approver", None),
        quote=getattr(args, "approval_quote", None),
        source=getattr(args, "approval_source", None),
        timestamp=getattr(args, "approval_time", None),
    )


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
    path = init_store(args.store, approver=args.approver)
    out: dict[str, Any] = {"store": str(path)}
    if args.approver:
        out["approver"] = args.approver
    return out


def _cmd_config(args: argparse.Namespace) -> dict[str, Any]:
    name = set_approver(args.store, args.approver)
    return {"store": str(Path(args.store).resolve()), "approver": name}


def _cmd_freeze(args: argparse.Namespace) -> dict[str, Any]:
    result = freeze_dir(args.folder, readonly=not args.no_readonly, register=args.register)
    return result.as_dict()


def _cmd_verify(args: argparse.Namespace) -> dict[str, Any]:
    out: dict[str, Any] = {"ok": True}
    if args.folder is not None:
        result = verify_dir(args.folder, manifest=args.manifest)
        out.update(result.as_dict())
        out["ok"] = True
    if args.store is not None:
        errata = ErrataLog(args.store).verify()
        out["errata"] = {"ok": True, "n": errata["n"]}
    if args.folder is None and args.store is None:
        raise FreezeError("verify requires a folder and/or --store")
    return out


def _cmd_try_log(args: argparse.Namespace) -> dict[str, Any]:
    ledger = _ledger_from_args(args)
    approval = _approval_from_args(args, args.store)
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
        ambiguity_hash=args.ambiguity_hash,
        approval=approval,
        after_the_fact=args.after_the_fact,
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


def _cmd_recipe_register(args: argparse.Namespace) -> dict[str, Any]:
    entry = RecipeRegistry(args.store).register(
        args.recipe_hash, who=args.who, note=args.note, timestamp=args.timestamp, kind=args.kind
    )
    return entry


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
    approval = _approval_from_args(args, args.store)
    path = store.open(
        args.name,
        prereg_hash=args.prereg_hash,
        prereg=args.prereg,
        dest=args.dest,
        who=args.who,
        approval=approval,
        recipe_hash=args.recipe_hash,
        ambiguity_hash=args.ambiguity_hash,
        for_scoring=args.for_scoring,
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
    return _escrow_from_args(args).commit(
        args.harness, args.table, who=args.who, blind=args.blind, reason=args.reason
    )


def _cmd_escrow_reveal(args: argparse.Namespace) -> dict[str, Any]:
    return _escrow_from_args(args).reveal(args.harness, args.table, who=args.who)


def _cmd_escrow_status(args: argparse.Namespace) -> dict[str, Any]:
    return _escrow_from_args(args).status().as_dict()


def _cmd_diff(args: argparse.Namespace) -> dict[str, Any]:
    keys = [k.strip() for k in args.keys.split(",") if k.strip()]
    names = [n.strip() for n in args.names.split(",")] if args.names else None
    blindness: dict[str, Any] = {}
    if args.store is not None and args.session:
        blindness.update(Escrow.in_store(args.store, args.session).blindness())
    for name in args.not_blind:
        blindness[name] = {"blind": False, "reason": args.reason}
    return diff_tables(
        list(args.tables),
        keys=keys,
        verdict_field=args.verdict,
        names=names,
        blindness=blindness or None,
        selection_rule=args.selection_rule,
    )


def _cmd_erratum_add(args: argparse.Namespace) -> dict[str, Any]:
    approval = _approval_from_args(args, args.store)
    return ErrataLog(args.store).add(
        text=args.text,
        ref=args.ref,
        ref_type=args.ref_type,
        prereg=args.prereg,
        ledger=args.ledger,
        who=args.who,
        approval=approval,
    )


def _cmd_erratum_verify(args: argparse.Namespace) -> dict[str, Any]:
    return ErrataLog(args.store).verify()


def _cmd_publish_log(args: argparse.Namespace) -> dict[str, Any]:
    approval = _approval_from_args(args, args.store)
    return PublishLog(args.store).append(
        what=args.what, who=args.who, destination=args.destination, note=args.note, approval=approval
    )


def _parse_int_list(text: str) -> list[int]:
    return [int(part.strip()) for part in text.split(",") if part.strip() != ""]


def _parse_str_list(text: str | None) -> list[str] | None:
    if text is None:
        return None
    return [part.strip() for part in text.split(",") if part.strip() != ""]


def _combo(args: argparse.Namespace) -> dict[str, Any] | None:
    combo = {
        "set": getattr(args, "combo_set", None),
        "candidate": getattr(args, "candidate", None),
        "N": getattr(args, "combo_N", None),
        "limit": getattr(args, "limit_name", None),
    }
    if all(v is None for v in combo.values()):
        return None
    return combo


def _cmd_exact_upper(args: argparse.Namespace) -> dict[str, Any]:
    report = exact_upper_report(args.k, args.n, conf=args.conf, strict=args.strict)
    report.update({"k": args.k, "n": args.n, "conf": args.conf})
    return report


def _cmd_bootstrap(args: argparse.Namespace) -> dict[str, Any]:
    return clustered_bootstrap_upper(
        _parse_int_list(args.errors),
        _parse_int_list(args.dens),
        seed=args.seed,
        seed_spec=args.seed_spec,
        reps=args.reps,
        percentile=args.percentile,
        cluster_ids=_parse_str_list(args.cluster_ids),
        combination=_combo(args),
        cluster_unit=args.cluster_unit,
        strict=args.strict,
    )


def _cmd_check_limit(args: argparse.Namespace) -> dict[str, Any]:
    clusters = {}
    if args.patient_errors:
        ids = _parse_str_list(args.patient_ids)
        e, d = _parse_int_list(args.patient_errors), _parse_int_list(args.patient_dens)
        clusters["patient"] = (ids, e, d) if ids else (e, d)
    if args.record_errors:
        ids = _parse_str_list(args.record_ids)
        e, d = _parse_int_list(args.record_errors), _parse_int_list(args.record_dens)
        clusters["record"] = (ids, e, d) if ids else (e, d)
    errors = _parse_int_list(args.errors) if args.errors else None
    dens = _parse_int_list(args.dens) if args.dens else None
    return check_rate_limit(
        errors,
        dens,
        args.limit,
        conf=args.conf,
        seed=args.seed,
        seed_spec=args.seed_spec,
        reps=args.reps,
        rule=args.rule,
        max_count=args.max_count,
        clusters=clusters or None,
        require_patient_and_record=args.require_patient_and_record,
        combination=_combo(args),
        strict=args.strict,
    )


def _cmd_cutoff(args: argparse.Namespace) -> dict[str, Any]:
    scores = [float(part.strip()) for part in args.scores.split(",") if part.strip() != ""]
    c = lowest_cutoff(scores, args.limit)
    return {"cutoff": c, "limit": args.limit, "n": len(scores)}


def _cmd_flagged(args: argparse.Namespace) -> dict[str, Any]:
    flagged = is_flagged(args.score, args.cutoff)
    return {"score": args.score, "cutoff": args.cutoff, "flagged": flagged}
