"""
deep.core.merge
~~~~~~~~~~~~~~~

Three-way merge of trees.

For every path the two sides are compared with their common ancestor. If only
one side changed it, that change wins; if both did, text files are merged line
by line (:func:`deep.core.linediff.merge3`). What cannot be decided is
returned as a :class:`Conflict` and never resolved silently.

Criss-cross histories have several common ancestors. They are merged into one
virtual ancestor first, as in Git's recursive strategy.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from deep.core.linediff import is_binary, merge3
from deep.core.worktree import (EXECUTABLE, FileMap, REGULAR, build_tree, commit_files, flatten_tree)
from deep.storage import odb
from deep.storage.objects import Tree, TreeEntry, fetch_promised, read_object

Entry = Tuple[str, str]  #: (mode, object ID)


@dataclass
class Conflict:
    """A path both sides changed in incompatible ways."""

    path: str
    kind: str  #: "content", "binary", "modify/delete", "mode" or "file/directory"
    base: Optional[Entry] = None
    ours: Optional[Entry] = None
    theirs: Optional[Entry] = None
    #: What to put into the working directory until the user decides.
    working: Optional[Entry] = None

    def describe(self, their_label: str = "theirs") -> str:
        if self.kind == "modify/delete":
            gone, kept = ("ours", their_label) if self.ours is None else (their_label, "ours")
            return f"CONFLICT (modify/delete): {self.path} deleted in {gone} and modified in {kept}"
        note = {"binary": " (binary file, kept ours)", "mode": " (file type differs)"}.get(self.kind, "")
        return f"CONFLICT ({self.kind}): merge conflict in {self.path}{note}"


@dataclass
class MergeResult:
    files: FileMap = field(default_factory=dict)  #: merged files, without conflicts
    conflicts: List[Conflict] = field(default_factory=list)

    def working_files(self) -> FileMap:
        """Files for the working directory, conflict markers included."""
        files = dict(self.files)
        files.update({c.path: c.working for c in self.conflicts if c.working})
        return files


def merge_files(objects_dir: Path, base: FileMap, ours: FileMap, theirs: FileMap,
                our_label: str = "OURS", their_label: str = "THEIRS") -> MergeResult:
    """Merge two file maps against their common ancestor."""
    result = MergeResult()
    paths = sorted(base.keys() | ours.keys() | theirs.keys())
    sides = [[side.get(path) for side in (base, ours, theirs)] for path in paths]
    fetch_promised(objects_dir, [entry[1] for three in sides if None not in three and len(set(three)) == 3
                                 for entry in three if entry[0] in (REGULAR, EXECUTABLE)])
    for path in paths:
        b, o, t = base.get(path), ours.get(path), theirs.get(path)
        if o == t or b == t:
            merged = o
        elif b == o:
            merged = t
        else:
            merged, conflict = _merge_entry(objects_dir, path, b, o, t, our_label, their_label)
            if conflict:
                result.conflicts.append(conflict)
                continue
        if merged:
            result.files[path] = merged
    _find_directory_conflicts(result, base, ours, theirs)
    return result


def _merge_entry(objects_dir: Path, path: str, b: Optional[Entry], o: Optional[Entry],
                 t: Optional[Entry], our_label: str, their_label: str
                 ) -> Tuple[Optional[Entry], Optional[Conflict]]:
    if o is None or t is None:
        return None, Conflict(path, "modify/delete", b, o, t, working=o or t)

    plain = (REGULAR, EXECUTABLE)
    if o[0] not in plain or t[0] not in plain:
        kind = "content" if o[0] == t[0] else "mode"
        return None, Conflict(path, kind, b, o, t, working=o)
    # With two modes to choose from, the changed one wins.
    mode = t[0] if b and b[0] == o[0] else o[0]
    if o[1] == t[1]:
        return (mode, o[1]), None
    if b and b[1] == t[1]:
        return (mode, o[1]), None
    if b and b[1] == o[1]:
        return (mode, t[1]), None

    data = [read_object(objects_dir, e[1]).data if e and e[0] in plain else b"" for e in (b, o, t)]
    if any(is_binary(d) for d in data):
        return None, Conflict(path, "binary", b, o, t, working=o)
    merged, count = merge3(data[0], data[1], data[2], our_label, their_label)
    entry = (mode, odb.write_raw(objects_dir, "blob", merged))
    return (None, Conflict(path, "content", b, o, t, working=entry)) if count else (entry, None)


def _find_directory_conflicts(result: MergeResult, base: FileMap, ours: FileMap, theirs: FileMap) -> None:
    """One side has a file where the other has a directory."""
    present = result.working_files()
    directories = set()
    for path in present:
        parts = path.split("/")
        directories.update("/".join(parts[:i]) for i in range(1, len(parts)))
    for path in sorted(directories & present.keys()):
        result.conflicts = [c for c in result.conflicts if c.path != path]
        result.files.pop(path, None)
        result.conflicts.append(Conflict(path, "file/directory", base.get(path),
                                         ours.get(path), theirs.get(path)))


# ── Common ancestors ─────────────────────────────────────────────────

def find_all_lcas(objects_dir: Path, sha_a: str, sha_b: str) -> List[str]:
    """All best common ancestors of two commits, newest first."""
    from deep.core.dag import CommitDag
    return CommitDag(objects_dir.parent).merge_bases(sha_a, sha_b)


def find_lca(objects_dir: Path, sha_a: str, sha_b: str) -> Optional[str]:
    """One best common ancestor, or ``None`` for unrelated histories."""
    bases = find_all_lcas(objects_dir, sha_a, sha_b)
    return bases[0] if bases else None


def merge_base_files(objects_dir: Path, sha_a: str, sha_b: str, depth: int = 0) -> FileMap:
    """Files of the common ancestor, merged into one if there are several."""
    bases = find_all_lcas(objects_dir, sha_a, sha_b)
    if not bases:
        return {}
    files = commit_files(objects_dir, bases[0])
    if depth > 8:
        return files
    for other in bases[1:]:
        ancestor = merge_base_files(objects_dir, bases[0], other, depth + 1)
        # A conflict between ancestors stays in the virtual ancestor with its
        # markers: both sides then differ from it and are compared directly.
        files = merge_files(objects_dir, ancestor, files,
                            commit_files(objects_dir, other)).working_files()
    return files


def merge_commits(objects_dir: Path, ours: str, theirs: str,
                  our_label: str = "OURS", their_label: str = "THEIRS") -> MergeResult:
    """Merge two commits."""
    return merge_files(objects_dir, merge_base_files(objects_dir, ours, theirs),
                       commit_files(objects_dir, ours), commit_files(objects_dir, theirs),
                       our_label, their_label)


# ── Tree level interface ─────────────────────────────────────────────

def _tree_entries_map_full(objects_dir: Path, tree_sha: Optional[str]) -> Dict[str, TreeEntry]:
    """Direct entries of a tree by name; empty without a tree."""
    if not tree_sha:
        return {}
    tree = read_object(objects_dir, tree_sha)
    return {e.name: e for e in tree.entries} if isinstance(tree, Tree) else {}


def _as_tree(objects_dir: Path, result: MergeResult) -> Tuple[str, List[str]]:
    files = dict(result.files)
    files.update({c.path: c.ours or c.theirs for c in result.conflicts
                  if c.kind != "file/directory" and (c.ours or c.theirs)})
    return build_tree(objects_dir, files), [c.path for c in result.conflicts]


def three_way_merge(objects_dir: Path, base_tree_sha: Optional[str], ours_tree_sha: Optional[str],
                    theirs_tree_sha: Optional[str]) -> Tuple[str, List[str]]:
    """Merge trees; returns the merged tree and the conflicting paths.

    The tree contains our version of conflicting paths.
    """
    base, ours, theirs = (flatten_tree(objects_dir, sha) if sha else {}
                          for sha in (base_tree_sha, ours_tree_sha, theirs_tree_sha))
    return _as_tree(objects_dir, merge_files(objects_dir, base, ours, theirs))


def recursive_merge(objects_dir: Path, sha_a: str, sha_b: str) -> Tuple[str, List[str]]:
    """Merge commits; returns the merged tree and the conflicting paths."""
    return _as_tree(objects_dir, merge_commits(objects_dir, sha_a, sha_b))
