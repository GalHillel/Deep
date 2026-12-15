"""
deep.core.stash
~~~~~~~~~~~~~~~

Puts uncommitted changes aside and brings them back later.

A stash is a commit of the working directory whose parents are the commit it
was made on and a commit of the index. The stack is the file ``refs/stash``,
one commit per line, newest last.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import List, Optional

from deep.core.constants import DEEP_DIR
from deep.core.errors import DeepError
from deep.core.identity import author_string, commit_time
from deep.core.merge import merge_files
from deep.core.refs import get_current_branch, is_valid_sha, resolve_head
from deep.core.status import compute_status
from deep.core.worktree import (WorktreeConflictError, build_tree, checkout_tree, commit_files,
                                file_mode, index_files, lstat, read_file)
from deep.storage import odb
from deep.storage.index import (DeepIndex, FLAG_CONFLICT, make_entry, read_index_no_lock,
                                write_index_no_lock)
from deep.storage.objects import Commit, read_object
from deep.storage.transaction import TransactionManager
from deep.utils.utils import AtomicWriter


def _stash_file(dg_dir: Path) -> Path:
    return dg_dir / "refs" / "stash"


def get_stash_list(dg_dir: Path) -> List[str]:
    """Stash commits, oldest first; the last one is ``stash@{0}``."""
    try:
        lines = _stash_file(dg_dir).read_text(encoding="utf-8").split()
    except FileNotFoundError:
        return []
    return [line for line in lines if is_valid_sha(line)]


def _write_stash_list(dg_dir: Path, stashes: List[str]) -> None:
    path = _stash_file(dg_dir)
    if not stashes:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with AtomicWriter(path, mode="w") as aw:
        aw.write("\n".join(stashes) + "\n")


def parse_stash_index(argument: Optional[str]) -> int:
    """``stash@{2}`` or ``2``; the newest stash without an argument."""
    if not argument:
        return 0
    match = re.fullmatch(r"(?:stash@\{)?(\d+)\}?", argument.strip())
    if not match:
        raise DeepError(f"'{argument}' is not a stash reference")
    return int(match.group(1))


def _position(stashes: List[str], index: int) -> int:
    if not stashes:
        raise DeepError("No stash entries found.")
    if not 0 <= index < len(stashes):
        raise DeepError(f"Index {index} is out of range for stash stack.")
    return len(stashes) - 1 - index


def save_stash(repo_root: Path, message: Optional[str] = None) -> Optional[str]:
    """Stash changes of tracked and staged files; go back to the last commit.

    Returns the stash commit, or ``None`` if there is nothing to stash.
    """
    dg_dir = repo_root / DEEP_DIR
    objects_dir = dg_dir / "objects"
    with TransactionManager(dg_dir) as tx:
        index = read_index_no_lock(dg_dir)
        if index.conflicts():
            raise DeepError("cannot stash while files have merge conflicts")
        head = resolve_head(dg_dir)
        if head is None:
            raise DeepError("you do not have the initial commit yet")
        status = compute_status(repo_root, index=index)
        if not status.is_dirty:
            return None

        working = DeepIndex(entries=dict(index.entries))
        for path in status.deleted:
            del working.entries[path]
        for path in status.modified:
            full = repo_root / path
            st = lstat(full)
            if st is None:
                raise DeepError(f"'{path}' disappeared while it was stashed")
            mode = file_mode(st, index.entries[path].mode)
            working.entries[path] = make_entry(
                path, odb.write_raw(objects_dir, "blob", read_file(full, st)), mode, st)

        identity = author_string(repo_root)
        now, timezone = commit_time()
        where = f"{get_current_branch(dg_dir) or '(detached HEAD)'}: {head[:7]}"

        def commit(tree: str, parents: List[str], text: str) -> str:
            return Commit(tree_sha=tree, parent_shas=parents, author=identity, committer=identity,
                          message=text, timestamp=now, timezone=timezone).write(objects_dir)

        staged = commit(build_tree(objects_dir, index_files(index)), [head], f"index on {where}")
        sha = commit(build_tree(objects_dir, index_files(working)), [head, staged],
                     message or f"WIP on {where}")

        # The stash is safe on disk before any file is touched.
        stashes = get_stash_list(dg_dir)
        _write_stash_list(dg_dir, stashes + [sha])
        tx.begin("stash", details=message or "")
        try:
            new_index = checkout_tree(repo_root, commit_files(objects_dir, head), working)
        except WorktreeConflictError:
            _write_stash_list(dg_dir, stashes)
            raise
        write_index_no_lock(dg_dir, new_index)
        tx.commit()
        return sha


def _apply(repo_root: Path, tx: TransactionManager, stash_sha: str) -> bool:
    """Merge a stash into the working directory; ``False`` on conflicts."""
    dg_dir = repo_root / DEEP_DIR
    objects_dir = dg_dir / "objects"
    stash = read_object(objects_dir, stash_sha)
    if not isinstance(stash, Commit):
        raise DeepError(f"{stash_sha} is not a stash")
    index = read_index_no_lock(dg_dir)
    if compute_status(repo_root, index=index).is_dirty:
        raise DeepError("your local changes would be overwritten by apply.\n"
                        "Please commit or stash them before applying.")

    head_files = commit_files(objects_dir, resolve_head(dg_dir))
    base = commit_files(objects_dir, stash.parent_shas[0] if stash.parent_shas else None)
    result = merge_files(objects_dir, base, head_files, commit_files(objects_dir, stash_sha))
    if any(c.kind == "file/directory" for c in result.conflicts):
        raise DeepError("the stash has a file where the project now has a directory")

    tx.begin("stash-apply", details=stash_sha)
    new_index = checkout_tree(repo_root, result.working_files(), index)
    # Like Git, only new files stay staged; other changes are unstaged.
    for path, (mode, sha) in head_files.items():
        entry = new_index.entries.get(path)
        if entry is None or (entry.mode, entry.content_hash) != (mode, sha):
            new_index.entries[path] = make_entry(path, sha, mode)
    for conflict in result.conflicts:
        entry = conflict.ours or conflict.theirs
        if entry:
            new_index.entries[conflict.path] = make_entry(conflict.path, entry[1], entry[0],
                                                          extra_flags=FLAG_CONFLICT)
    write_index_no_lock(dg_dir, new_index)
    tx.commit()
    for conflict in result.conflicts:
        print(conflict.describe("the stash"), file=sys.stderr)
    if result.conflicts:
        print("Stash applied with conflicts. Please resolve them and run 'deep add <file>'.\n"
              "The stash was kept.", file=sys.stderr)
    return not result.conflicts


def apply_stash(repo_root: Path, index: int = 0) -> bool:
    """Apply a stash and keep it on the stack."""
    dg_dir = repo_root / DEEP_DIR
    with TransactionManager(dg_dir) as tx:
        stashes = get_stash_list(dg_dir)
        return _apply(repo_root, tx, stashes[_position(stashes, index)])


def pop_stash(repo_root: Path, index: int = 0) -> bool:
    """Apply a stash and drop it if there were no conflicts."""
    dg_dir = repo_root / DEEP_DIR
    with TransactionManager(dg_dir) as tx:
        stashes = get_stash_list(dg_dir)
        position = _position(stashes, index)
        if not _apply(repo_root, tx, stashes[position]):
            return False
        dropped = stashes.pop(position)
        _write_stash_list(dg_dir, stashes)
    print(f"Dropped refs/stash@{{{index}}} ({dropped[:7]})")
    return True


def drop_stash(repo_root: Path, index: int = 0) -> None:
    """Remove a stash from the stack."""
    dg_dir = repo_root / DEEP_DIR
    with TransactionManager(dg_dir, use_index_lock=False):
        stashes = get_stash_list(dg_dir)
        dropped = stashes.pop(_position(stashes, index))
        _write_stash_list(dg_dir, stashes)
    print(f"Dropped refs/stash@{{{index}}} ({dropped[:7]})")


def clear_stash(repo_root: Path) -> None:
    """Delete all stashes."""
    dg_dir = repo_root / DEEP_DIR
    with TransactionManager(dg_dir, use_index_lock=False):
        _write_stash_list(dg_dir, [])
    print("Stash cleared.")
