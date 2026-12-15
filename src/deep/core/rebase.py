"""
deep.core.rebase
~~~~~~~~~~~~~~~~

Replays commits on top of another commit.

Everything happens in the object store first. Files, index and branch move
only after every commit applied, so a conflict leaves the repository as it was.
"""

from __future__ import annotations

from pathlib import Path
from typing import List

from deep.core.dag import CommitDag
from deep.core.errors import DeepError
from deep.core.identity import author_string, commit_time
from deep.core.merge import merge_files
from deep.core.worktree import build_tree, commit_files
from deep.storage.objects import Commit, read_object


class RebaseConflictError(DeepError):
    """A commit does not apply cleanly on the new base."""


def commits_to_replay(dg_dir: Path, head: str, onto: str) -> List[str]:
    """Commits only ``head`` has, parents first. Merge commits are left out:
    the commits they brought in are replayed one by one."""
    dag = CommitDag(dg_dir)
    own = set(dag.walk([head], exclude=[onto]))
    ordered: List[str] = []
    seen = set()
    stack = [(head, False)]
    while stack:
        sha, expanded = stack.pop()
        if expanded:
            ordered.append(sha)
        elif sha in own and sha not in seen:
            seen.add(sha)
            stack.append((sha, True))
            stack.extend((p, False) for p in reversed(dag.parents(sha)))
    return [sha for sha in ordered if len(dag.parents(sha)) < 2]


def replay(repo_root: Path, dg_dir: Path, head: str, onto: str) -> str:
    """Apply the commits of ``head`` on top of ``onto``; return the new tip.

    Author, author date and message are kept. A commit whose changes are
    already in ``onto`` is skipped.

    Raises:
        RebaseConflictError: A commit conflicts. Nothing has changed.
    """
    objects_dir = dg_dir / "objects"
    identity = author_string(repo_root, warn=True)
    tip = onto
    files = commit_files(objects_dir, onto)
    tip_commit = read_object(objects_dir, onto)
    for sha in commits_to_replay(dg_dir, head, onto):
        commit = read_object(objects_dir, sha)
        before = commit_files(objects_dir, commit.parent_shas[0]) if commit.parent_shas else {}
        after = commit_files(objects_dir, sha)
        result = merge_files(objects_dir, before, files, after)
        if result.conflicts:
            paths = ", ".join(c.path for c in result.conflicts)
            raise RebaseConflictError(f"CONFLICT applying commit {sha[:7]}: Conflict in {paths}")
        if result.files == files and before != after:
            continue
        files = result.files
        now, timezone = commit_time()
        replayed = Commit(
            tree_sha=build_tree(objects_dir, files), parent_shas=[tip],
            author=commit.author, timestamp=commit.timestamp, timezone=commit.timezone,
            committer=identity, committer_timestamp=now, committer_timezone=timezone,
            message=commit.message, sequence_id=tip_commit.sequence_id + 1,
        )
        tip = replayed.write(objects_dir)
        tip_commit = replayed
    return tip
