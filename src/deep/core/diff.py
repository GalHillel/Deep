"""
deep.core.diff
~~~~~~~~~~~~~~

Differences between commits, the index and the working directory.

Patches use Git's format, so ``deep diff > change.patch`` can be applied with
``git apply`` or ``patch -p1``, and code review tools can display it.
"""

from __future__ import annotations

import stat
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from deep.core.constants import DEEP_DIR
from deep.core.linediff import is_binary, unified_hunks
from deep.core.refs import resolve_head
from deep.core.worktree import (GITLINK, FileMap, commit_files, entry_matches, file_mode, flatten_tree,
                                lstat, read_file)
from deep.storage import odb
from deep.storage.index import read_index
from deep.storage.objects import Commit, Tag, Tree, fetch_promised, read_object


@dataclass
class Side:
    """One version of a file."""
    mode: str
    sha: str
    data: bytes


@dataclass
class FileChange:
    path: str
    old: Optional[Side]
    new: Optional[Side]

    def hunks(self) -> List[bytes]:
        return unified_hunks(self.old.data if self.old else b"", self.new.data if self.new else b"")

    @property
    def binary(self) -> bool:
        return any(side is not None and is_binary(side.data) for side in (self.old, self.new))

    def counts(self) -> Tuple[int, int]:
        """Added and deleted lines."""
        if self.binary:
            return 0, 0
        lines = self.hunks()
        return (sum(line.startswith(b"+") for line in lines), sum(line.startswith(b"-") for line in lines))

    def patch(self) -> bytes:
        """The change as a Git patch."""
        old, new = self.old, self.new
        header = [f"diff --git a/{self.path} b/{self.path}"]
        if old is None and new is not None:
            header.append(f"new file mode {new.mode}")
        elif new is None and old is not None:
            header.append(f"deleted file mode {old.mode}")
        elif old and new and old.mode != new.mode:
            header += [f"old mode {old.mode}", f"new mode {new.mode}"]
        old_sha, new_sha = old.sha if old else odb.NULL_SHA, new.sha if new else odb.NULL_SHA
        if old_sha != new_sha:
            same_mode = f" {new.mode}" if old and new and old.mode == new.mode else ""
            header.append(f"index {old_sha[:10]}..{new_sha[:10]}{same_mode}")
        a = f"a/{self.path}" if old else "/dev/null"
        b = f"b/{self.path}" if new else "/dev/null"
        body: List[bytes] = []
        if old_sha != new_sha:
            if self.binary:
                header.append(f"Binary files {a} and {b} differ")
            else:
                body = self.hunks()
                if body:
                    header += [f"--- {a}", f"+++ {b}"]
        return ("\n".join(header) + "\n").encode("utf-8", "surrogateescape") + b"".join(body)

    @property
    def text(self) -> str:
        """The patch for display; bytes that are no UTF-8 are replaced."""
        return self.patch().decode("utf-8", "replace")


# ── Collecting changes ───────────────────────────────────────────────

def _stored(objects_dir: Path, entry: Optional[Tuple[str, str]]) -> Optional[Side]:
    if entry is None:
        return None
    mode, sha = entry
    if mode == GITLINK:
        return Side(mode, sha, f"Subproject commit {sha}\n".encode())
    return Side(mode, sha, read_object(objects_dir, sha).data)


def _on_disk(repo_root: Path, path: str, recorded_mode: str) -> Optional[Side]:
    st = lstat(repo_root / path)
    if st is None or stat.S_ISDIR(st.st_mode):
        return None
    data = read_file(repo_root / path, st)
    return Side(file_mode(st, recorded_mode), odb.object_sha("blob", data), data)


def _tree_files(objects_dir: Path, sha: str) -> FileMap:
    """Files of a commit, tag or tree."""
    obj = read_object(objects_dir, sha)
    while isinstance(obj, Tag):
        sha = obj.target_sha
        obj = read_object(objects_dir, sha)
    if isinstance(obj, Commit):
        sha = obj.tree_sha
    elif not isinstance(obj, Tree):
        raise ValueError(f"{sha} is neither a commit nor a tree")
    return flatten_tree(objects_dir, sha)


def compare_files(objects_dir: Path, old: FileMap, new: FileMap) -> List[FileChange]:
    paths = [path for path in sorted(old.keys() | new.keys()) if old.get(path) != new.get(path)]
    fetch_promised(objects_dir, [entry[1] for path in paths for entry in (old.get(path), new.get(path))
                                 if entry and entry[0] != GITLINK])
    return [FileChange(path, _stored(objects_dir, old.get(path)), _stored(objects_dir, new.get(path)))
            for path in paths]


def tree_changes(dg_dir: Path, old_sha: Optional[str], new_sha: str) -> List[FileChange]:
    """Changes between two commits or trees; ``None`` is the empty tree."""
    objects_dir = dg_dir / "objects"
    return compare_files(objects_dir, _tree_files(objects_dir, old_sha) if old_sha else {},
                         _tree_files(objects_dir, new_sha))


def index_changes(repo_root: Path) -> List[FileChange]:
    """Staged changes: the last commit against the index."""
    dg_dir = repo_root / DEEP_DIR
    objects_dir = dg_dir / "objects"
    staged = {p: (e.mode, e.content_hash) for p, e in read_index(dg_dir).entries.items()}
    return compare_files(objects_dir, commit_files(objects_dir, resolve_head(dg_dir)), staged)


def working_tree_changes(repo_root: Path, commit_sha: Optional[str] = None) -> List[FileChange]:
    """Tracked files on disk against the index, or against a commit."""
    dg_dir = repo_root / DEEP_DIR
    objects_dir = dg_dir / "objects"
    index = read_index(dg_dir)
    changes = []
    base: Dict[str, Tuple[str, str]] = {p: (e.mode, e.content_hash) for p, e in index.entries.items()}
    if commit_sha is not None:
        base = commit_files(objects_dir, commit_sha)
    for path in sorted(base.keys() | index.entries.keys()):
        entry = index.entries.get(path)
        recorded = base.get(path)
        if entry is not None and (entry.skip_worktree or entry_matches(repo_root, path, entry, index)):
            if recorded == (entry.mode, entry.content_hash):
                continue
            if entry.skip_worktree:
                changes.append(FileChange(path, _stored(objects_dir, recorded),
                                          _stored(objects_dir, (entry.mode, entry.content_hash))))
                continue
        if entry is None and commit_sha is not None:
            new = None  # removed from the index: an untracked leftover does not count
        else:
            new = _on_disk(repo_root, path, entry.mode if entry else "100644")
        old = _stored(objects_dir, recorded)
        if old is None and new is None:
            continue
        if old and new and (old.mode, old.sha) == (new.mode, new.sha):
            continue
        changes.append(FileChange(path, old, new))
    return changes


# ── (path, text) pairs for other modules ─────────────────────────────

Pairs = List[Tuple[str, str]]


def diff_blobs(objects_dir: Path, sha_a: Optional[str], sha_b: Optional[str], rel_path: str) -> Optional[str]:
    """Patch between two blobs, or ``None`` if they are equal."""
    if sha_a == sha_b:
        return None
    sides = [_stored(objects_dir, ("100644", sha)) if sha else None for sha in (sha_a, sha_b)]
    return FileChange(rel_path, sides[0], sides[1]).text


def diff_trees(dg_dir: Path, sha1: Optional[str], sha2: str) -> Pairs:
    return [(c.path, c.text) for c in tree_changes(dg_dir, sha1, sha2)]


def diff_index_vs_head(repo_root: Path) -> Pairs:
    return [(c.path, c.text) for c in index_changes(repo_root)]


def diff_working_tree(repo_root: Path, include_untracked: bool = False) -> Pairs:
    """Unstaged changes; with ``include_untracked``, new files as additions."""
    changes = working_tree_changes(repo_root)
    if include_untracked:
        from deep.core.status import compute_status
        for path in compute_status(repo_root).untracked:
            side = _on_disk(repo_root, path, "100644")
            if side:
                changes.append(FileChange(path, None, side))
    return [(c.path, c.text) for c in sorted(changes, key=lambda c: c.path)]


# ── Output ───────────────────────────────────────────────────────────

def print_changes(changes: List[FileChange]) -> None:
    """Write patches to standard output, coloured on a terminal.

    Redirected output keeps the exact bytes, so it can be applied.
    """
    from deep.utils.ux import Color
    if not Color.USE_COLOR:
        data = b"".join(c.patch() for c in changes)
        sys.stdout.flush()
        buffer = getattr(sys.stdout, "buffer", None)
        if buffer is not None:
            buffer.write(data)
            buffer.flush()
        else:
            sys.stdout.write(data.decode("utf-8", "replace"))
        return
    for change in changes:
        for line in change.text.splitlines():
            if line.startswith("@@"):
                print(Color.wrap(Color.CYAN, line))
            elif line.startswith(("+++", "---", "diff ", "index ", "new file", "deleted file", "old mode",
                                  "new mode")):
                print(Color.wrap(Color.BOLD, line))
            elif line.startswith("+"):
                print(Color.wrap(Color.GREEN, line))
            elif line.startswith("-"):
                print(Color.wrap(Color.RED, line))
            else:
                print(line)


def print_stat(changes: List[FileChange]) -> None:
    """One line per file and a total, like ``diffstat``."""
    total_added = total_deleted = 0
    counts = [c.counts() for c in changes]
    width = max((len(c.path) for c in changes), default=0)
    largest = max((added + deleted for added, deleted in counts), default=0)
    scale = min(1.0, 50 / largest) if largest else 1.0
    for change, (added, deleted) in zip(changes, counts):
        total_added += added
        total_deleted += deleted
        if change.binary:
            print(f" {change.path:<{width}} | Bin")
            continue
        plus = "+" * (max(1, round(added * scale)) if added else 0)
        minus = "-" * (max(1, round(deleted * scale)) if deleted else 0)
        print(f" {change.path:<{width}} | {added + deleted:>4} {plus}{minus}".rstrip())
    print(f" {len(changes)} {'file' if len(changes) == 1 else 'files'} changed, "
          f"{total_added} {'insertion' if total_added == 1 else 'insertions'}(+), "
          f"{total_deleted} {'deletion' if total_deleted == 1 else 'deletions'}(-)")
