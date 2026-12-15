"""
deep.commands.diff_cmd
~~~~~~~~~~~~~~~~~~~~~~
``deep diff`` command implementation.
"""

from __future__ import annotations

import sys

from deep.core.constants import DEEP_DIR
from deep.core.diff import index_changes, print_changes, print_stat, tree_changes, working_tree_changes
from deep.core.errors import DeepCLIException, DeepError
from deep.core.refs import find_merge_base, resolve_commit
from deep.core.repository import find_repo


def run(args) -> None:
    """Execute the ``diff`` command."""
    try:
        repo_root = find_repo()
    except FileNotFoundError as exc:
        print(f"Deep: error: {exc}", file=sys.stderr)
        raise DeepCLIException(1)

    dg_dir = repo_root / DEEP_DIR
    revisions = list(getattr(args, "revisions", None) or [])
    cached = getattr(args, "cached", False)
    merge_base = False
    if len(revisions) == 1 and ".." in revisions[0]:
        separator = "..." if "..." in revisions[0] else ".."
        merge_base = separator == "..."
        revisions = [r or "HEAD" for r in revisions[0].split(separator, 1)]
    if len(revisions) > 2 or (cached and revisions):
        print("Deep: error: give at most two revisions, and none with --cached", file=sys.stderr)
        raise DeepCLIException(1)
    try:
        commits = [resolve_commit(dg_dir, r) for r in revisions]
    except DeepError as exc:
        print(f"Deep: error: Invalid revision: {exc}", file=sys.stderr)
        raise DeepCLIException(1)

    if len(commits) == 2:
        base = (find_merge_base(dg_dir, *commits) if merge_base else commits[0]) or commits[0]
        changes = tree_changes(dg_dir, base, commits[1])
    elif cached:
        changes = index_changes(repo_root)
    else:
        changes = working_tree_changes(repo_root, commits[0] if commits else None)

    if getattr(args, "stat", False):
        print_stat(changes)
    else:
        print_changes(changes)
