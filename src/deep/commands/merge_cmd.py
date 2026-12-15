"""
deep.commands.merge_cmd
~~~~~~~~~~~~~~~~~~~~~~~
Deep ``merge <branch>`` command implementation.

Fast-forwards if the current branch has no commits of its own, otherwise makes
a merge commit. On conflicts everything that merged cleanly is staged, the
conflicting files get markers, and ``deep commit`` or ``deep merge --abort``
finishes the merge.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import List

from deep.core.audit import AuditLog
from deep.core.constants import DEEP_DIR
from deep.core.errors import DeepCLIException, DeepError
from deep.core.hooks import run_hook
from deep.core.identity import author_identity
from deep.core.merge import MergeResult, find_lca, merge_commits
from deep.core.refs import get_branch, get_current_branch, resolve_commit, resolve_head
from deep.core.repository import (clear_merge_state, find_repo, read_pseudo_ref, switch_to_commit,
                                  write_pseudo_ref)
from deep.core.telemetry import TelemetryCollector, Timer
from deep.core.worktree import build_tree, checkout_tree
from deep.storage.index import FLAG_CONFLICT, make_entry, read_index_no_lock, write_index_no_lock
from deep.storage.transaction import TransactionManager
from deep.utils.utils import AtomicWriter


def _fail(message: str) -> DeepCLIException:
    print(f"Deep: error: {message}", file=sys.stderr)
    return DeepCLIException(1)


def abort(repo_root: Path) -> None:
    """Give up a conflicted merge and return to the commit before it."""
    dg_dir = repo_root / DEEP_DIR
    with TransactionManager(dg_dir) as tx:
        head = resolve_head(dg_dir)
        if not read_pseudo_ref(dg_dir, "MERGE_HEAD") or not head:
            raise _fail("there is no merge to abort (MERGE_HEAD missing).")
        print("Aborting merge: resetting working directory and index to HEAD.")
        switch_to_commit(repo_root, tx, "reset-hard", head, details="merge --abort", force=True,
                         save_orig_head=False)
        clear_merge_state(dg_dir)


def stop_with_conflicts(repo_root: Path, tx: TransactionManager, result: MergeResult,
                        merge_head: str, message: str, label: str) -> None:
    """Put a conflicted merge into the index and the working directory."""
    dg_dir = repo_root / DEEP_DIR
    tx.begin("merge-conflict", details=message)
    index = checkout_tree(repo_root, result.working_files(), read_index_no_lock(dg_dir))
    for conflict in result.conflicts:
        entry = conflict.ours or conflict.theirs
        if entry:
            index.entries[conflict.path] = make_entry(conflict.path, entry[1], entry[0],
                                                      extra_flags=FLAG_CONFLICT)
    write_index_no_lock(dg_dir, index)
    listing = "\n".join(f"#\t{c.path}" for c in result.conflicts)
    with AtomicWriter(dg_dir / "MERGE_MSG", mode="w") as aw:
        aw.write(f"{message}\n\n# Conflicts:\n{listing}\n")
    write_pseudo_ref(dg_dir, "MERGE_HEAD", merge_head)
    tx.commit()
    for conflict in result.conflicts:
        print(conflict.describe(label), file=sys.stderr)
    print(f"Deep: CONFLICT in: {', '.join(c.path for c in result.conflicts)}", file=sys.stderr)
    print("Deep: fix conflicts, run 'deep add <file>' for each, and then run 'deep commit'.\n"
          "Deep: to give up, run 'deep merge --abort'.", file=sys.stderr)


def run(args) -> None:
    """Execute the ``merge`` command."""
    try:
        repo_root = find_repo()
    except FileNotFoundError as exc:
        raise _fail(str(exc))

    dg_dir = repo_root / DEEP_DIR
    objects_dir = dg_dir / "objects"
    if getattr(args, "abort", False):
        abort(repo_root)
        return
    if resolve_head(dg_dir) is None:
        raise _fail("no commits on current branch.")
    revision = args.branch
    if not revision:
        raise _fail("merge branch required unless using --abort.")

    with TransactionManager(dg_dir) as tx, Timer(TelemetryCollector(dg_dir), "merge"):
        if read_pseudo_ref(dg_dir, "MERGE_HEAD"):
            raise _fail("a merge is already in progress. Commit it or run 'deep merge --abort'.")
        head = str(resolve_head(dg_dir))
        try:
            target = resolve_commit(dg_dir, revision)
        except DeepError:
            raise _fail(f"revision '{revision}' not found.")

        from deep.core.status import compute_status
        if compute_status(repo_root, index=read_index_no_lock(dg_dir)).is_dirty:
            raise _fail("working directory not clean. Please commit or stash your changes.")

        base = find_lca(objects_dir, head, target)
        if base == target:
            print("Already up to date.")
            return
        branch = get_current_branch(dg_dir)

        if base == head and not getattr(args, "no_ff", False):
            print(f"Updating {head[:7]}..{target[:7]}")
            switch_to_commit(repo_root, tx, "merge", target, details=f"fast-forward merge {revision}",
                             crash_point="MERGE_BEFORE_REF_UPDATE")
            print("Fast-forward")
            merged = target
        else:
            if base is None and not getattr(args, "allow_unrelated", False):
                raise _fail("refusing to merge unrelated histories "
                            "(use --allow-unrelated-histories if this is intended).")
            kind = "branch" if get_branch(dg_dir, revision) else "commit"
            message = getattr(args, "message", None) or \
                f"Merge {kind} '{revision}' into {branch or 'HEAD'}"
            result = merge_commits(objects_dir, head, target)
            if result.conflicts:
                stop_with_conflicts(repo_root, tx, result, target, message, revision)
                raise DeepCLIException(1)
            merged = create_merge_commit(repo_root, result, [head, target], message)
            switch_to_commit(repo_root, tx, "merge", merged, details=f"3-way merge {revision}",
                             crash_point="MERGE_BEFORE_REF_UPDATE")
            print(f"Deep: merge made by 3-way merge: {merged[:7]}")

    AuditLog(dg_dir).record(author_identity(repo_root)[0], "merge", ref=branch or "HEAD", sha=merged,
                            details=f"merged {revision}")
    run_hook(dg_dir, "post-merge", args=[merged])


def create_merge_commit(repo_root: Path, result: MergeResult, parents: List[str], message: str) -> str:
    from deep.commands.commit_cmd import make_commit

    objects_dir = repo_root / DEEP_DIR / "objects"
    name, email = author_identity(repo_root, warn=True)
    tree = build_tree(objects_dir, result.files)
    return make_commit(objects_dir, tree, parents, message, f"{name} <{email}>").write(objects_dir)
