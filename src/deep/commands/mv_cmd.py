"""
deep.commands.mv_cmd
~~~~~~~~~~~~~~~~~~~~
Deep ``mv`` command implementation.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from deep.core.constants import DEEP_DIR
from deep.core.errors import DeepCLIException
from deep.core.repository import find_repo
from deep.core.worktree import check_paths
from deep.storage.index import DeepIndexEntry, path_hash, read_index_no_lock, write_index_no_lock
from deep.storage.transaction import TransactionManager


def _fail(message: str) -> DeepCLIException:
    print(f"Deep: error: {message}", file=sys.stderr)
    return DeepCLIException(1)


def run(args) -> None:
    """Execute the ``mv`` command."""
    try:
        repo_root = find_repo()
    except FileNotFoundError as exc:
        raise _fail(str(exc))

    dg_dir = repo_root / DEEP_DIR
    source = Path(os.path.abspath(args.source))
    target = Path(os.path.abspath(args.destination))
    if not os.path.lexists(source):
        raise _fail(f"bad source, source={args.source}")
    # "mv File file" on a case-insensitive disk is a rename, not a conflict.
    same_file = os.path.lexists(target) and os.path.samefile(source, target)
    if target.is_dir() and not same_file:
        target = target / source.name
    if os.path.lexists(target) and not same_file:
        raise _fail(f"destination exists, source={args.source}, destination={args.destination}")
    try:
        rel_source = source.relative_to(repo_root).as_posix()
    except ValueError:
        raise _fail(f"source '{args.source}' is outside the repository.")
    try:
        rel_target = target.relative_to(repo_root).as_posix()
    except ValueError:
        raise _fail(f"destination '{args.destination}' is outside the repository.")
    if rel_source == "." or rel_target.startswith(rel_source + "/"):
        raise _fail("cannot move a directory into itself")

    with TransactionManager(dg_dir) as tx:
        index = read_index_no_lock(dg_dir)
        moved = {p: rel_target + p[len(rel_source):] for p in index.entries
                 if p == rel_source or p.startswith(rel_source + "/")}
        if not moved:
            raise _fail(f"source '{args.source}' is not tracked.")
        if any(index.entries[p].conflicted for p in moved):
            raise _fail("resolve the merge conflicts in these files first")
        check_paths(moved.values())

        tx.begin("mv", details=f"{rel_source} -> {rel_target}")
        target.parent.mkdir(parents=True, exist_ok=True)
        entries = {new: index.entries.pop(old) for old, new in moved.items()}
        for path, entry in entries.items():
            # Content and stat data stay valid: a rename changes neither.
            index.entries[path] = DeepIndexEntry(entry.content_hash, entry.mtime_ns, entry.size,
                                                 path_hash(path), entry.flags)
        os.rename(source, target)
        try:
            write_index_no_lock(dg_dir, index)
        except Exception:
            os.rename(target, source)
            raise
        tx.commit()
    print(f"Renamed {rel_source} -> {rel_target}")
