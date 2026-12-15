"""
deep.core.blame
~~~~~~~~~~~~~~~

Finds the commit that last changed each line of a file.

Every line starts out blamed on the newest commit. A line that is already
in a parent's version is passed on to that parent; what no parent has was
written by the commit itself.
"""

from __future__ import annotations

import heapq
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

from deep.core.linediff import matching_blocks, split_lines
from deep.core.refs import resolve_head
from deep.storage.objects import Commit, Tree, read_object


@dataclass
class BlameHunk:
    commit_sha: str
    author: str
    timestamp: float
    start_line: int  # 1-indexed
    num_lines: int


def _find_blob(objects_dir: Path, tree_sha: str, path: str) -> Optional[str]:
    """Blob of one path; only the trees on the way to it are read."""
    sha = tree_sha
    for part in path.split("/"):
        tree = read_object(objects_dir, sha)
        if not isinstance(tree, Tree):
            return None
        entry = next((e for e in tree.entries if e.name == part), None)
        if entry is None:
            return None
        sha = entry.sha
    return sha


def file_at(objects_dir: Path, commit: Commit, path: str) -> Optional[bytes]:
    """Content of one file at a commit, or None if it is not there."""
    sha = _find_blob(objects_dir, commit.tree_sha, path)
    if sha is None:
        return None
    blob = read_object(objects_dir, sha)
    return None if isinstance(blob, Tree) else blob.data


def get_blame(dg_dir: Path, rel_path: str, commit_sha: str = "") -> List[BlameHunk]:
    """Line origins of a file at a commit; empty if the commit lacks the file."""
    objects_dir = dg_dir / "objects"
    start = commit_sha or resolve_head(dg_dir)
    if not start:
        return []
    commit = read_object(objects_dir, start)
    data = file_at(objects_dir, commit, rel_path) if isinstance(commit, Commit) else None
    if data is None:
        return []

    versions = {start: split_lines(data)}
    owners: List[str] = [start] * len(versions[start])
    # Per commit: its line number -> line numbers in the version asked for.
    pending: Dict[str, Dict[int, List[int]]] = {start: {i: [i] for i in range(len(owners))}}
    queue = [(-commit.timestamp, start)]
    while queue:
        _, sha = heapq.heappop(queue)
        open_lines = pending.pop(sha, {})
        if not open_lines:
            continue
        lines = versions[sha]
        for parent_sha in read_object(objects_dir, sha).parent_shas:
            parent = read_object(objects_dir, parent_sha)
            if parent_sha not in versions:
                parent_data = file_at(objects_dir, parent, rel_path)
                if parent_data is None:
                    continue
                versions[parent_sha] = split_lines(parent_data)
            passed: Dict[int, List[int]] = {}
            for old, new, size in matching_blocks(versions[parent_sha], lines):
                for k in range(size):
                    if new + k in open_lines:
                        passed[old + k] = open_lines.pop(new + k)
            if passed:
                waiting = pending.setdefault(parent_sha, {})
                for line, finals in passed.items():
                    waiting.setdefault(line, []).extend(finals)
                heapq.heappush(queue, (-parent.timestamp, parent_sha))
        for finals in open_lines.values():
            for line in finals:
                owners[line] = sha

    hunks: List[BlameHunk] = []
    for number, sha in enumerate(owners, 1):
        if hunks and hunks[-1].commit_sha == sha:
            hunks[-1].num_lines += 1
        else:
            owner = read_object(objects_dir, sha)
            hunks.append(BlameHunk(sha, owner.author, owner.timestamp, number, 1))
    return hunks
