"""preregkit: freeze preregs, log tries, gate sealed data, escrow blind results, check limits."""

from .approval import make_approval, set_approver
from .diff import diff_tables
from .errata import ErrataLog
from .escrow import Escrow
from .freeze import freeze_dir, verify_dir
from .ledger import TryLedger
from .publish import PublishLog
from .recipes import RecipeRegistry
from .stats import (
    check_rate_limit,
    clustered_bootstrap_upper,
    combination_seed,
    exact_upper,
    is_flagged,
    lowest_cutoff,
    sort_clusters,
)
from .unlock import SealStore

__version__ = "0.2.0"
__all__ = [
    "__version__",
    "freeze_dir",
    "verify_dir",
    "TryLedger",
    "SealStore",
    "Escrow",
    "ErrataLog",
    "RecipeRegistry",
    "PublishLog",
    "diff_tables",
    "exact_upper",
    "clustered_bootstrap_upper",
    "check_rate_limit",
    "combination_seed",
    "sort_clusters",
    "is_flagged",
    "lowest_cutoff",
    "make_approval",
    "set_approver",
]
