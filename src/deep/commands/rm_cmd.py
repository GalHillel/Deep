"""
deep.commands.rm_cmd
~~~~~~~~~~~~~~~~~~~~
Deep ``rm`` command implementation.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import List

from deep.core.constants import DEEP_DIR
from deep.core.errors import DeepCLIException
from deep.core.refs import resolve_head
from deep.core.repository import find_repo
from deep.core.worktree import commit_files, entry_matches, lstat, remove_file
from deep.storage.index import read_index_no_lock, remove_multiple_from_index
from deep.storage.transaction import TransactionManager


def _fail(message: str) -> DeepCLIException:
    print(f"Deep: error: {message}", file=sys.stderr)
    return DeepCLIException(1)


def run(args) -> None:
    """Execute the ``rm`` command."""
    try:
        repo_root = find_repo()
    except FileNotFoundError as exc:
        raise _fail(str(exc))

    dg_dir = repo_root / DEEP_DIR
    cached = getattr(args, "cached", False)

    with TransactionManager(dg_dir) as tx:
        index = read_index_no_lock(dg_dir)
        selected: List[str] = []
        for argument in args.files:
            full = Path(os.path.abspath(argument))
            try:
                rel = full.relative_to(repo_root).as_posix()
            except ValueError:
                raise _fail(f"{argument} is outside the repository.")
            if rel in index.entries:
                selected.append(rel)
                continue
            below = [p for p in index.entries if rel == "." or p.startswith(rel + "/")]
            if below and not getattr(args, "recursive", False):
                raise _fail(f"'{rel}' is a directory (use -r to remove).")
            if not below:
                if full.is_file():
                    raise _fail(f"'{rel}' is not tracked.")
                raise _fail(f"'{rel}' did not match any files.")
            selected += below
        selected = sorted(set(selected))

        if not getattr(args, "force", False) and not cached:
            head = commit_files(dg_dir / "objects", resolve_head(dg_dir))
            unsaved = []
            for path in selected:
                entry = index.entries[path]
                if lstat(repo_root / path) is None or entry.skip_worktree:
                    continue
                if (head.get(path) != (entry.mode, entry.content_hash)
                        or not entry_matches(repo_root, path, entry, index)):
                    unsaved.append(path)
            if unsaved:
                raise _fail("these files have changes that are not committed:\n"
                            + "\n".join(f"  {p}" for p in unsaved)
                            + "\nUse --cached to keep the files, or -f to delete them anyway.")

        tx.begin("rm", details=" ".join(args.files))
        if not cached:
            for path in selected:
                remove_file(repo_root, path)
        remove_multiple_from_index(dg_dir, selected)
        tx.commit()
    for path in selected:
        print(f"rm '{path}'")
