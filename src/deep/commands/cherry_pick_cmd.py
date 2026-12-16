"""
deep.commands.cherry_pick_cmd
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
``deep cherry-pick <commit>...`` and ``deep revert <commit>...``.

Both are three-way merges with an unusual common ancestor. Cherry-pick merges
the commit with its parent as the ancestor, which applies what the commit
changed. Revert swaps the two, which takes the change back.

Each commit is a transaction of its own. A conflict is left in the working
directory like that of a merge: ``deep commit`` or ``--abort`` finishes it.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Optional

from deep.commands.commit_cmd import make_commit
from deep.commands.merge_cmd import abort, stop_with_conflicts
from deep.core.audit import AuditLog
from deep.core.constants import DEEP_DIR
from deep.core.errors import DeepCLIException, DeepError
from deep.core.identity import author_identity
from deep.core.merge import MergeResult, merge_files
from deep.core.refs import get_current_branch, resolve_commit, resolve_head
from deep.core.repository import find_repo, require_no_operation, switch_to_commit
from deep.core.worktree import build_tree, commit_files
from deep.storage.index import read_index_no_lock
from deep.storage.objects import Commit, read_object, read_shallow
from deep.storage.transaction import TransactionManager


def _parent(dg_dir: Path, commit: Commit, sha: str, mainline: Optional[int]) -> Optional[str]:
    """The parent that the change of a commit is measured from."""
    parents = commit.parent_shas
    if parents and sha in read_shallow(dg_dir):
        raise DeepError(f"the commit before {sha[:7]} is not in this shallow clone, so its change is unknown.")
    if len(parents) > 1:
        if mainline is None:
            raise DeepError(f"{sha[:7]} is a merge. Choose the parent to compare it with: -m 1 is the branch "
                            "that was merged into.")
        if not 1 <= mainline <= len(parents):
            raise DeepError(f"{sha[:7]} has {len(parents)} parents, not {mainline}.")
        return parents[mainline - 1]
    if mainline is not None:
        raise DeepError(f"-m was given, but {sha[:7]} is not a merge.")
    return parents[0] if parents else None


def _message(commit: Commit, sha: str, parent: Optional[str], operation: str, record_origin: bool) -> str:
    if operation == "cherry-pick":
        if not record_origin:
            return commit.message
        return f"{commit.message.rstrip()}\n\n(cherry picked from commit {sha})\n"
    subject = (commit.message.splitlines() or [""])[0]
    reversing = f", reversing\nchanges made to {parent}" if len(commit.parent_shas) > 1 else ""
    return f'Revert "{subject}"\n\nThis reverts commit {sha}{reversing}.\n'


def _apply(repo_root: Path, tx: TransactionManager, sha: str, operation: str, args) -> Optional[str]:
    """Commit one change on top of HEAD. ``None``: HEAD has it already."""
    dg_dir = repo_root / DEEP_DIR
    objects_dir = dg_dir / "objects"
    head = str(resolve_head(dg_dir))
    commit = read_object(objects_dir, sha)
    parent = _parent(dg_dir, commit, sha, args.mainline)
    without = commit_files(objects_dir, parent) if parent else {}
    with_change = commit_files(objects_dir, sha)
    ours = commit_files(objects_dir, head)
    if operation == "cherry-pick":
        result: MergeResult = merge_files(objects_dir, without, ours, with_change)
    else:
        result = merge_files(objects_dir, with_change, ours, without)

    message = _message(commit, sha, parent, operation, getattr(args, "record_origin", False))
    if result.conflicts:
        stop_with_conflicts(repo_root, tx, result, sha, message, sha[:7], operation=operation)
        raise DeepCLIException(1)
    if result.files == ours:
        return None

    name, email = author_identity(repo_root, warn=True)
    original = {} if operation == "revert" else {
        "author": commit.author, "author_time": commit.timestamp, "author_timezone": commit.timezone}
    new = make_commit(objects_dir, build_tree(objects_dir, result.files), [head], message,
                      f"{name} <{email}>", **original).write(objects_dir)
    switch_to_commit(repo_root, tx, operation, new, details=f"{operation} {sha}",
                     crash_point="PICK_BEFORE_REF_UPDATE")
    return new


def _run(args, operation: str) -> None:
    try:
        repo_root = find_repo()
    except FileNotFoundError as exc:
        raise DeepError(str(exc))
    dg_dir = repo_root / DEEP_DIR
    if args.abort:
        abort(repo_root, operation)
        return
    if not args.commits:
        raise DeepError("name at least one commit.")
    if resolve_head(dg_dir) is None:
        raise DeepError("no commits on current branch.")
    commits = [resolve_commit(dg_dir, revision) for revision in args.commits]

    from deep.core.status import compute_status
    for position, sha in enumerate(commits):
        with TransactionManager(dg_dir) as tx:
            require_no_operation(dg_dir)
            if compute_status(repo_root, index=read_index_no_lock(dg_dir)).is_dirty:
                raise DeepError("working directory not clean. Please commit or stash your changes.")
            try:
                new = _apply(repo_root, tx, sha, operation, args)
            except DeepCLIException:
                waiting = commits[position + 1:]
                if waiting:
                    print(f"Deep: not applied yet: {' '.join(c[:7] for c in waiting)}", file=sys.stderr)
                raise
            branch = get_current_branch(dg_dir)
        if new is None:
            print(f"{sha[:7]} changes nothing here, so there is nothing to commit.")
            continue
        AuditLog(dg_dir).record(author_identity(repo_root)[0], operation, ref=branch or "HEAD", sha=new,
                                details=sha)
        subject = read_object(dg_dir / "objects", new).message.splitlines()[0]
        print(f"[{branch or 'detached HEAD'} {new[:7]}] {subject}")


def run_cherry_pick(args) -> None:
    """Execute the ``cherry-pick`` command."""
    _run(args, "cherry-pick")


def run_revert(args) -> None:
    """Execute the ``revert`` command."""
    _run(args, "revert")
