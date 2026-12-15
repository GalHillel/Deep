"""
deep.commands.reset_cmd
~~~~~~~~~~~~~~~~~~~~~~~
Deep ``reset`` command implementation.

``reset [--hard|--soft] [<commit>]`` moves the current branch to a commit. The
default also resets the index, and ``--hard`` the working directory as well,
discarding local changes.

``reset [<commit>] <path>...`` only takes the paths out of the index again. The
branch and the files stay as they are.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import List

from deep.core.constants import DEEP_DIR
from deep.core.errors import DeepCLIException, DeepError
from deep.core.refs import (get_current_branch, resolve_commit, resolve_head, resolve_revision,
                            update_branch, update_head)
from deep.core.repository import (_get_tree_files, clear_merge_state, find_repo, switch_to_commit,  # noqa: F401
                                  write_pseudo_ref)
from deep.core.worktree import commit_files, entry_matches
from deep.storage.index import DeepIndex, make_entry, read_index_no_lock, write_index_no_lock
from deep.storage.transaction import TransactionManager


def _is_tracked(repo_root: Path, argument: str) -> bool:
    """Whether the index has this path, or files below it."""
    try:
        rel = Path(os.path.abspath(argument)).relative_to(repo_root).as_posix()
    except ValueError:
        return False
    dg_dir = repo_root / DEEP_DIR
    head = resolve_head(dg_dir)
    known = {*read_index_no_lock(dg_dir).entries, *(commit_files(dg_dir / "objects", head) if head else ())}
    return any(p == rel or p.startswith(rel + "/") for p in known)


def _unstage(repo_root: Path, tx: TransactionManager, revision: str, paths: List[str]) -> None:
    """Give the index entries of *paths* the version they have in *revision*."""
    dg_dir = repo_root / DEEP_DIR
    committed = commit_files(dg_dir / "objects", resolve_commit(dg_dir, revision)) if resolve_head(dg_dir) else {}
    index = read_index_no_lock(dg_dir)
    selected = set()
    for argument in paths:
        try:
            rel = Path(os.path.abspath(argument)).relative_to(repo_root).as_posix()
        except ValueError:
            raise DeepError(f"path '{argument}' is outside repository.")
        matches = [p for p in {*committed, *index.entries} if rel == "." or p == rel or p.startswith(rel + "/")]
        if not matches:
            raise DeepError(f"'{argument}' is neither a commit nor a file that Deep tracks.")
        selected.update(matches)

    tx.begin("reset_paths", details=" ".join(paths))
    changed = 0
    for path in selected:
        old, new = index.entries.get(path), committed.get(path)
        if new is None:
            del index.entries[path]
        elif old is not None and (old.mode, old.content_hash) == new and not old.conflicted:
            continue
        else:
            index.entries[path] = make_entry(path, new[1], new[0])
        changed += 1
    write_index_no_lock(dg_dir, index)
    tx.commit()
    print(f"Deep: unstaged {changed} file{'' if changed == 1 else 's'}.")


def run(args) -> None:
    """Execute the ``reset`` command."""
    try:
        repo_root = find_repo()
    except FileNotFoundError as exc:
        print(f"Deep: error: {exc}", file=sys.stderr)
        raise DeepCLIException(1)

    dg_dir = repo_root / DEEP_DIR
    mode = "soft" if getattr(args, "soft", False) else "hard" if getattr(args, "hard", False) else "mixed"
    revision = args.commit or "HEAD"
    paths = list(getattr(args, "paths", None) or [])
    separator = "--" in sys.argv[1:]

    with TransactionManager(dg_dir) as tx:
        # The first word may be a commit or a file. Moving the branch when a file
        # was meant would be bad, so a word that is both is refused.
        if args.commit and args.commit != "HEAD" or paths:
            is_commit = resolve_revision(dg_dir, revision) is not None
            if separator and not paths or not is_commit and (paths or os.path.lexists(revision)
                                                             or _is_tracked(repo_root, revision)):
                paths, revision = [revision, *paths], "HEAD"
            elif is_commit and not paths and os.path.lexists(revision):
                raise DeepError(f"'{revision}' is both a commit and a file. Write 'deep reset -- {revision}' "
                                f"for the file or 'deep reset {revision}~0' for the commit.")
        if paths:
            if mode != "mixed":
                raise DeepError(f"--{mode} works on a whole commit, not on single files")
            _unstage(repo_root, tx, revision, paths)
            return
        try:
            target = resolve_commit(dg_dir, revision)
        except DeepError:
            print(f"Deep: error: commit '{revision}' does not exist.", file=sys.stderr)
            raise DeepCLIException(1)

        if mode == "hard":
            switch_to_commit(repo_root, tx, "reset-hard", target, details=f"reset hard to {revision}",
                             force=True, crash_point="RESET_BEFORE_REF_UPDATE")
            clear_merge_state(dg_dir)
        else:
            branch = get_current_branch(dg_dir)
            previous = resolve_head(dg_dir)
            old_index = read_index_no_lock(dg_dir)
            if mode == "soft" and old_index.conflicts():
                raise DeepError("cannot do a soft reset in the middle of a merge")
            tx.begin(
                operation=f"reset-{mode}",
                details=f"reset {mode} to {revision}",
                target_object_id=target,
                branch_ref=f"refs/heads/{branch}" if branch else "HEAD",
                previous_commit_sha=previous or "",
            )
            if mode == "mixed":
                index = DeepIndex()
                for path, (file_mode, sha) in commit_files(dg_dir / "objects", target).items():
                    old = old_index.entries.get(path)
                    same = (old is not None and (old.mode, old.content_hash) == (file_mode, sha)
                            and not old.conflicted
                            and (old.skip_worktree or entry_matches(repo_root, path, old, old_index)))
                    index.entries[path] = old if same else make_entry(path, sha, file_mode)
                write_index_no_lock(dg_dir, index)
                clear_merge_state(dg_dir)
            if os.environ.get("DEEP_CRASH_TEST") == "RESET_BEFORE_REF_UPDATE":
                raise BaseException("Deep: simulated crash before ref update")
            if previous:
                write_pseudo_ref(dg_dir, "ORIG_HEAD", previous)
            if branch:
                update_branch(dg_dir, branch, target)
            else:
                update_head(dg_dir, target)
            tx.commit()
    print(f"Deep: HEAD is now at {target[:7]} ({mode} reset)")
