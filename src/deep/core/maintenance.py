"""
deep.core.maintenance
~~~~~~~~~~~~~~~~~~~~~

Routine housekeeping: the commit-graph index and packing loose objects.
"""

from __future__ import annotations

import time
from pathlib import Path

from deep.core.constants import DEEP_DIR
from deep.core.gc import repack
from deep.storage import odb
from deep.storage.commit_graph import build_history_graph
from deep.storage.transaction import TransactionManager

MAINTENANCE_LOG = "maintenance_log"
INTERVAL = 24 * 3600
LOOSE_LIMIT = 100


def count_loose_objects(dg_dir: Path) -> int:
    return sum(1 for _ in odb.iter_loose(dg_dir / "objects"))


def should_run_maintenance(dg_dir: Path) -> bool:
    """True if the last run was more than a day ago."""
    try:
        last_run = float((dg_dir / MAINTENANCE_LOG).read_text().strip())
    except (OSError, ValueError):
        return True
    return time.time() - last_run > INTERVAL


def run_maintenance(repo_root: Path, force: bool = False, quiet: bool = False) -> bool:
    """Run all tasks that are due. Returns ``False`` if it was too early."""
    say = (lambda text: None) if quiet else print
    dg_dir = repo_root / DEEP_DIR
    if not force and not should_run_maintenance(dg_dir):
        return False
    with TransactionManager(dg_dir) as tx:
        tx.begin("maintenance")
        commits = build_history_graph(dg_dir)
        say(f"Deep: commit-graph covers {commits} commits.")
        loose = count_loose_objects(dg_dir)
        if force or loose > LOOSE_LIMIT:
            result = repack(dg_dir)
            say(f"Deep: packed {result.packed} objects." if result.pack_id
                else "Deep: objects are already packed.")
        else:
            say(f"Deep: {loose} loose objects, no packing needed.")
        (dg_dir / MAINTENANCE_LOG).write_text(str(time.time()))
        tx.commit()
    return True
