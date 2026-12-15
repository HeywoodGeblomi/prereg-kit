"""preregkit: freeze preregs, log tries, gate sealed data, escrow blind results, check limits."""

from .diff import diff_tables
from .escrow import Escrow
from .freeze import freeze_dir, verify_dir
from .ledger import TryLedger
from .stats import check_rate_limit, clustered_bootstrap_upper, exact_upper
from .unlock import SealStore

__version__ = "0.1.0"
__all__ = [
    "__version__",
    "freeze_dir",
    "verify_dir",
    "TryLedger",
    "SealStore",
    "Escrow",
    "diff_tables",
    "exact_upper",
    "clustered_bootstrap_upper",
    "check_rate_limit",
]
