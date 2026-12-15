"""
deep.commands.gc_cmd
~~~~~~~~~~~~~~~~~~~~
``deep gc`` command implementation.
"""

from __future__ import annotations

import sys

from deep.core.constants import DEEP_DIR
from deep.core.errors import DeepCLIException
from deep.core.gc import QUARANTINE_DAYS, collect_garbage
from deep.core.repository import find_repo
from deep.storage.transaction import TransactionManager


def run(args) -> None:
    """Execute the ``gc`` command."""
    try:
        repo_root = find_repo()
    except FileNotFoundError as exc:
        print(f"Deep: error: {exc}", file=sys.stderr)
        raise DeepCLIException(1)

    dry_run = getattr(args, "dry_run", False)
    with TransactionManager(repo_root / DEEP_DIR) as tx:
        tx.begin("gc")
        unused, before = collect_garbage(repo_root, dry_run=dry_run,
                                         verbose=getattr(args, "verbose", False),
                                         prune_expire=getattr(args, "prune", 3600))
        tx.commit()

    if dry_run:
        print("Cleanup summary (dry-run):")
        print(f"  Unreachable objects: {unused} of {before}")
        print("Run without --dry-run to move those older than the --prune age to quarantine.")
        return
    print("Garbage collection complete.")
    if unused:
        print(f"  Relocated {unused} unreachable objects to .deep/quarantine, "
              f"where they are kept for {QUARANTINE_DAYS} days.")
    else:
        print("  No unreachable objects required pruning.")
    print(f"  {before - unused} objects remaining.")
