"""
deep.commands.ultra_cmd
~~~~~~~~~~~~~~~~~~~~~~~
``deep ultra``: full optimization in one command (garbage collection,
packing, and the commit-graph index).
"""

from __future__ import annotations

import sys
import time

from deep.core.constants import DEEP_DIR
from deep.core.errors import DeepCLIException
from deep.core.gc import collect_garbage
from deep.core.repository import find_repo
from deep.storage.commit_graph import build_history_graph
from deep.storage.transaction import TransactionManager


def run(args) -> None:
    """Execute the ``ultra`` command."""
    try:
        repo_root = find_repo()
    except FileNotFoundError as exc:
        print(f"Deep: error: {exc}", file=sys.stderr)
        raise DeepCLIException(1)
    dg_dir = repo_root / DEEP_DIR

    def size() -> int:
        return sum(f.stat().st_size for f in (dg_dir / "objects").rglob("*") if f.is_file())

    start, before = time.perf_counter(), size()
    with TransactionManager(dg_dir) as tx:
        tx.begin("ultra")
        unused, total = collect_garbage(repo_root)
        print(f"[1/2] Packed {total - unused} objects, quarantined {unused} unused ones.")
        commits = build_history_graph(dg_dir)
        print(f"[2/2] Commit graph rebuilt for {commits} commits.")
        tx.commit()
    print(f"Done in {time.perf_counter() - start:.2f}s. "
          f"Object store: {before / 1024:.1f} KiB -> {size() / 1024:.1f} KiB.")
