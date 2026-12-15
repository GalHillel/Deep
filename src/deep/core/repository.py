"""
deep.core.repository
~~~~~~~~~~~~~~~~~~~~

Repository initialization, discovery, and path management.

This module handles the creation of the internal ``.deep`` directory structure
and provides utilities to find the repository root from any sub-directory.
The on-disk layout is designed for Deep consistency and performance.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING, Dict, Optional, Tuple, Union

from deep.core.constants import DEEP_DIR
from deep.core.refs import (
    get_branch,
    get_current_branch,
    is_valid_sha,
    list_branches,
    resolve_commit,
    resolve_head,
    resolve_revision,
    update_branch,
    update_head,
    validate_ref_name,
)
from deep.utils.utils import AtomicWriter, DeepError

if TYPE_CHECKING:
    from deep.storage.transaction import TransactionManager


def _get_dg_path(repo_root: Path) -> Path:
    """Return the absolute path to the internal repository directory for a given root."""
    return repo_root / DEEP_DIR

def init_repo(path: Union[str, Path] = ".", bare: bool = False) -> Path:
    """Initialize a new empty Deep repository."""

    repo_root = Path(path).resolve()
    # For bare repos, the root itself is the deep dir
    dg = repo_root if bare else _get_dg_path(repo_root)

    # Validate that we're not trying to initialize inside an existing file
    if not bare and repo_root.exists() and not repo_root.is_dir():
        raise FileExistsError(f"Target repository root exists but is not a directory: {repo_root}")

    # If the internal directory already exists, treat init as idempotent.
    if dg.exists():
        if not dg.is_dir():
            raise FileExistsError(f"Deep internal path exists but is not a directory: {dg}")
    else:
        # Create directory tree for a brand-new repository.
        (dg / "objects").mkdir(parents=True, exist_ok=True)
        
        from deep.utils.system import make_directory_hidden
        make_directory_hidden(dg)

        (dg / "refs" / "heads").mkdir(parents=True, exist_ok=True)
        (dg / "objects" / "vault").mkdir(parents=True, exist_ok=True)

    # Initialise configuration with format_version = 2
    
    # config needs to look inside dg for bare repos, but Config takes repo_root
    # We will set config path explicitly if needed, but it seems Config uses repo_root / DEEP_DIR / "config"
    # To fix this, we should write the config manually to dg / "config"
    config_path = dg / "config"
    if not config_path.exists():
        with AtomicWriter(config_path, mode="w") as aw:
            aw.write("[core]\n\tformat_version = 2\n")
            if bare:
                aw.write("\tbare = true\n")

    # Ensure core subdirectories always exist (self-healing for partial setups).
    (dg / "objects").mkdir(parents=True, exist_ok=True)
    (dg / "refs" / "heads").mkdir(parents=True, exist_ok=True)

    # HEAD → default branch is "main" if HEAD is missing or empty.
    head_path = dg / "HEAD"
    head_needs_init = (not head_path.exists()) or not head_path.read_text(encoding="utf-8").strip()
    if head_needs_init:
        with AtomicWriter(head_path, mode="w") as aw:
            aw.write("ref: refs/heads/main\n")

    # Empty index (DeepIndex v1 binary format)
    if not bare:
        from deep.storage.index import DeepIndex, write_index # type: ignore
        index_path = dg / "index"
        index_needs_init = (not index_path.exists()) or index_path.stat().st_size == 0
        if index_needs_init:
            write_index(dg, DeepIndex())

    return dg


def find_repo(start: Union[str, Path] | None = None) -> Path:
    """Walk up from *start* (default: cwd) to find an internal Deep directory.

    Args:
        start: Directory to begin the search from.

    Returns:
        Resolved path to the repository root (the parent of the internal directory).
    """
    current = Path(start or Path.cwd()).resolve()
    while True:
        candidate = current / DEEP_DIR
        if candidate.is_dir():
            return current
        parent = current.parent
        if parent == current:
            raise FileNotFoundError(
                "Not a Deep repository (or any of the parent directories)"
            )
        current = parent


def _simulate_crash(point: str, what: str) -> None:
    """Stop like a crash would, for the recovery tests."""
    if os.environ.get("DEEP_CRASH_TEST") == point:
        raise BaseException(f"Deep: simulated crash {what}")


def switch_to_commit(repo_root: Path, tx: "TransactionManager", operation: str, target_sha: str, *,
                     details: str = "", force: bool = False, head_value: str = "",
                     new_branch: str = "", crash_point: str = "", save_orig_head: bool = True) -> None:
    """Move files, index and reference to a commit as one transaction.

    The current branch (or a detached HEAD) moves to ``target_sha``. For a
    checkout pass ``head_value``, the new content of HEAD, and the branch
    stays where it is. After a crash, the write-ahead log finishes the move.

    Raises:
        WorktreeConflictError: local work would be lost. Nothing was changed.
    """
    from deep.core.worktree import checkout_tree, commit_files, finish_interrupted_switch
    from deep.storage.index import read_index_no_lock, write_index_no_lock

    dg_dir = repo_root / DEEP_DIR
    objects_dir = dg_dir / "objects"
    branch = None if head_value else get_current_branch(dg_dir)
    previous = resolve_head(dg_dir)
    target_files = commit_files(objects_dir, target_sha)
    index = read_index_no_lock(dg_dir)

    tx.begin(
        operation=operation,
        details=details,
        target_object_id=target_sha,
        branch_ref=f"refs/heads/{branch}" if branch else "HEAD",
        previous_commit_sha=previous or "",
        head_value=head_value,
    )
    _simulate_crash("CHECKOUT_BEFORE_WD_UPDATE", "before working directory update")
    new_index = checkout_tree(repo_root, target_files, index, force=force)
    try:
        write_index_no_lock(dg_dir, new_index)
        if crash_point:
            _simulate_crash(crash_point, "before ref update")
        if save_orig_head and previous and not head_value:
            write_pseudo_ref(dg_dir, "ORIG_HEAD", previous)
        if new_branch:
            update_branch(dg_dir, new_branch, target_sha)
        if branch:
            update_branch(dg_dir, branch, target_sha)
        else:
            update_head(dg_dir, head_value or target_sha)
    except Exception:
        # The transaction restores the index; the files must match it.
        finish_interrupted_switch(repo_root, target_files, {
            p: (e.mode, e.content_hash) for p, e in index.entries.items()})
        raise
    _simulate_crash("CHECKOUT_AFTER_HEAD_UPDATE", "after HEAD update")
    tx.commit()


def write_pseudo_ref(dg_dir: Path, name: str, sha: str) -> None:
    """Write a file such as ORIG_HEAD or MERGE_HEAD."""
    with AtomicWriter(dg_dir / name, mode="w") as aw:
        aw.write(sha + "\n")


def read_pseudo_ref(dg_dir: Path, name: str) -> Optional[str]:
    """Object ID in a file such as MERGE_HEAD, or ``None``."""
    try:
        value = (dg_dir / name).read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError):
        return None
    return value if is_valid_sha(value) else None


#: What ``deep commit`` can be in the middle of, and the file that says so.
OPERATION_HEADS = {"merge": "MERGE_HEAD", "cherry-pick": "CHERRY_PICK_HEAD", "revert": "REVERT_HEAD"}


def operation_in_progress(dg_dir: Path) -> Optional[Tuple[str, str]]:
    """The operation that stopped at a conflict, and the commit it was applying.

    A cherry-pick or revert belongs to the commit it started on (PICK_ONTO).
    Once HEAD is elsewhere it is over, even if a crash left its files behind.
    """
    for operation, name in OPERATION_HEADS.items():
        sha = read_pseudo_ref(dg_dir, name)
        if sha and (operation == "merge" or read_pseudo_ref(dg_dir, "PICK_ONTO") == resolve_head(dg_dir)):
            return operation, sha
    return None


def require_no_operation(dg_dir: Path) -> None:
    found = operation_in_progress(dg_dir)
    if found:
        raise DeepError(f"a {found[0]} is already in progress. Commit it or run 'deep {found[0]} --abort'.")


def clear_merge_state(dg_dir: Path) -> None:
    """Forget a merge, cherry-pick or revert. The message goes first: alone it would be used again."""
    for name in ("MERGE_MSG", *OPERATION_HEADS.values(), "PICK_ONTO"):
        (dg_dir / name).unlink(missing_ok=True)


def require_nothing_staged(repo_root: Path) -> None:
    from deep.core.worktree import commit_files, index_files
    from deep.storage.index import read_index_no_lock

    dg_dir = repo_root / DEEP_DIR
    found = operation_in_progress(dg_dir)
    if found:
        raise DeepError(f"you are in the middle of a {found[0]}. Commit it or run 'deep {found[0]} --abort' first.")
    if index_files(read_index_no_lock(dg_dir)) != commit_files(dg_dir / "objects", resolve_head(dg_dir)):
        raise DeepError("you have staged changes. Please commit or stash them before switching.")


def checkout(repo_root: Path, target: str, create_branch: bool = False, force: bool = False,
             tx: Optional["TransactionManager"] = None, start_point: Optional[str] = None) -> str:
    """Switch to a branch or commit; returns a description of the new HEAD.

    Local edits to files that are equal in both commits are kept. Without
    ``force``, anything that would lose work is refused before it starts.
    """
    from deep.storage.transaction import TransactionManager

    if tx is None:
        with TransactionManager(repo_root / DEEP_DIR) as own:
            return checkout(repo_root, target, create_branch, force, own, start_point)

    dg_dir = repo_root / DEEP_DIR
    if create_branch:
        validate_ref_name(target)
        if target in list_branches(dg_dir):
            raise DeepError(f"branch already exists: {target}")
        head = resolve_head(dg_dir)
        start = resolve_commit(dg_dir, start_point) if start_point else head
        if start != head:
            if not force:
                require_nothing_staged(repo_root)
            switch_to_commit(repo_root, tx, "checkout", str(start), details=f"checkout -b {target}",
                             force=force, head_value=f"ref: refs/heads/{target}", new_branch=target)
            return f"switched to a new branch '{target}'"
        tx.begin("checkout_new_branch", details=target)
        if head:
            update_branch(dg_dir, target, head)
        update_head(dg_dir, f"ref: refs/heads/{target}")
        tx.commit()
        return f"switched to a new branch '{target}'"

    is_branch = get_branch(dg_dir, target) is not None
    if not is_branch and resolve_revision(dg_dir, target) is None:
        raise DeepError(f"'{target}' is not a branch or a valid commit SHA")
    commit_sha = get_branch(dg_dir, target) if is_branch else resolve_commit(dg_dir, target)

    current = get_current_branch(dg_dir)
    if is_branch and current == target and not force:
        return f"already on '{target}'"
    if not force:
        require_nothing_staged(repo_root)

    switch_to_commit(repo_root, tx, "checkout", str(commit_sha), details=f"checkout {target}",
                     force=force, head_value=f"ref: refs/heads/{target}" if is_branch else str(commit_sha))
    if force:
        clear_merge_state(dg_dir)
    return f"switched to branch '{target}'" if is_branch else f"HEAD is now at {str(commit_sha)[:7]} (detached)"


def _get_tree_files(objects_dir: Path, tree_sha: str, prefix: str = "") -> Dict[str, str]:
    """``{path: blob ID}`` for every file of a tree."""
    from deep.core.worktree import flatten_tree
    return {p: sha for p, (_, sha) in flatten_tree(objects_dir, tree_sha, prefix).items()}
