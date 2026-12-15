"""
deep.core.status
~~~~~~~~~~~~~~~~

Compares three states of the project: the last commit, the index and the
working directory.

- **Staged**: the index differs from the last commit.
- **Modified** / **Deleted**: the working directory differs from the index.
- **Untracked**: not in the index and not ignored.
- **Conflicted**: a merge left the file for the user to resolve.

Files whose size and modification time are unchanged since they were staged
are not read again. The exception is a file modified about when the index was
written ("racily clean"): its time stamp proves nothing, so it is hashed.
"""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Set

from deep.core.constants import DEEP_DIR
from deep.core.ignore import IgnoreEngine
from deep.core.refs import resolve_head
from deep.core.worktree import commit_files, entry_matches
from deep.storage.index import DeepIndex, read_index


@dataclass
class StatusResult:
    """Structured result from the status engine."""
    staged_new: List[str] = field(default_factory=list)
    staged_modified: List[str] = field(default_factory=list)
    staged_deleted: List[str] = field(default_factory=list)
    modified: List[str] = field(default_factory=list)
    deleted: List[str] = field(default_factory=list)
    untracked: List[str] = field(default_factory=list)
    conflicted: List[str] = field(default_factory=list)

    # Remote tracking metrics
    ahead_count: int = 0
    behind_count: int = 0
    remote: Optional[str] = None
    remote_branch: Optional[str] = None

    @property
    def has_staged(self) -> bool:
        return bool(self.staged_new or self.staged_modified or self.staged_deleted)

    @property
    def is_dirty(self) -> bool:
        """Whether tracked files have uncommitted changes."""
        return bool(self.has_staged or self.modified or self.deleted or self.conflicted)


def list_working_files(repo_root: Path, ignore: Optional[IgnoreEngine] = None,
                       tracked: Optional[Set[str]] = None, start: str = "",
                       nested: Optional[List[str]] = None) -> List[str]:
    """Files in the working directory, as paths relative to its root.

    Leaves out repository metadata, nested repositories and, with ``ignore``,
    ignored files that are not in ``tracked``. The nested repositories are
    appended to ``nested``.
    """
    files: List[str] = []
    stack = [start]
    while stack:
        base = stack.pop()
        try:
            with os.scandir(repo_root / base if base else repo_root) as it:
                entries = list(it)
        except OSError:
            continue
        for entry in entries:
            name = entry.name
            if name in (DEEP_DIR, ".git"):
                continue
            path = f"{base}/{name}" if base else name
            if entry.is_dir(follow_symlinks=False):
                if ignore is not None and ignore.is_ignored(path, is_dir=True):
                    continue
                if (os.path.isdir(os.path.join(entry.path, DEEP_DIR))
                        or os.path.exists(os.path.join(entry.path, ".git"))):
                    if nested is not None:
                        nested.append(path)
                    continue
                stack.append(path)
            elif (ignore is None or (tracked is not None and path in tracked)
                  or not ignore.is_ignored(path)):
                files.append(path)
    return files


def _changed_entries(repo_root: Path, index: DeepIndex) -> "tuple[List[str], List[str]]":
    """Tracked files that are modified or missing on disk."""
    def check(item):
        path, entry = item
        try:
            if entry_matches(repo_root, path, entry, index):
                return None
            return path, os.path.lexists(repo_root / path)
        except OSError:
            return path, True  # unreadable: report it instead of hiding it

    items = [(p, e) for p, e in index.entries.items() if not e.skip_worktree and not e.conflicted]
    if len(items) < 200:
        results = list(map(check, items))
    else:
        with ThreadPoolExecutor(max_workers=min(os.cpu_count() or 4, 16)) as pool:
            results = list(pool.map(check, items, chunksize=64))
    found = [r for r in results if r]
    return sorted(p for p, exists in found if exists), sorted(p for p, exists in found if not exists)


def compute_status(repo_root: Path, index: Optional[DeepIndex] = None) -> StatusResult:
    """Compute the full repository status.

    Pass ``index`` if the caller holds the index lock.
    """
    dg_dir = repo_root / DEEP_DIR
    result = StatusResult()
    if index is None:
        index = read_index(dg_dir)

    head = commit_files(dg_dir / "objects", resolve_head(dg_dir))
    for path, entry in sorted(index.entries.items()):
        if entry.conflicted:
            result.conflicted.append(path)
        elif path not in head:
            result.staged_new.append(path)
        elif head[path] != (entry.mode, entry.content_hash):
            result.staged_modified.append(path)
    result.staged_deleted = sorted(head.keys() - index.entries.keys())

    result.modified, result.deleted = _changed_entries(repo_root, index)
    ignore = IgnoreEngine(repo_root)
    result.untracked = sorted(p for p in list_working_files(repo_root, ignore) if p not in index.entries)

    _compare_with_upstream(repo_root, dg_dir, result)
    return result


def _compare_with_upstream(repo_root: Path, dg_dir: Path, result: StatusResult) -> None:
    from deep.core.config import Config
    from deep.core.dag import CommitDag
    from deep.core.refs import get_current_branch, get_remote_ref

    branch = get_current_branch(dg_dir)
    if not branch:
        return
    config = Config(repo_root)
    remote = config.get(f"branch.{branch}.remote")
    merge_ref = config.get(f"branch.{branch}.merge") or ""
    if not remote or not merge_ref:
        return
    remote_branch = merge_ref[len("refs/heads/"):] if merge_ref.startswith("refs/heads/") else merge_ref
    local_sha, remote_sha = resolve_head(dg_dir), get_remote_ref(dg_dir, remote, remote_branch)
    if local_sha and remote_sha:
        result.remote, result.remote_branch = remote, remote_branch
        result.ahead_count, result.behind_count = CommitDag(dg_dir).ahead_behind(local_sha, remote_sha)


def _get_head_tree_entries(dg_dir: Path) -> Dict[str, str]:
    """``{path: blob ID}`` of the last commit."""
    return {p: sha for p, (_, sha) in commit_files(dg_dir / "objects", resolve_head(dg_dir)).items()}
