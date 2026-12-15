"""
deep.core.integrity
~~~~~~~~~~~~~~~~~~~

The repository check behind ``deep fsck``, ``deep doctor`` and ``deep verify``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Set

from deep.core.config import get_promisor_remote
from deep.core.gc import root_objects
from deep.core.refs import all_ref_shas, read_head, resolve_head
from deep.storage import odb
from deep.storage.index import CorruptIndexError
from deep.storage.objects import Commit, parse_object, read_shallow, walk_reachable


@dataclass
class IntegrityReport:
    checked: int = 0
    #: Objects whose stored data is damaged, with the reason.
    corrupt: Dict[str, str] = field(default_factory=dict)
    #: Objects something refers to but that are not stored, with the referrer.
    missing: Dict[str, str] = field(default_factory=dict)
    #: Refs, HEAD and index entries that point to nothing.
    broken_refs: List[str] = field(default_factory=list)
    #: Stored objects nothing refers to. They are harmless.
    dangling: Set[str] = field(default_factory=set)
    commits: Dict[str, Commit] = field(default_factory=dict)
    unborn: bool = False

    @property
    def healthy(self) -> bool:
        return not (self.corrupt or self.missing or self.broken_refs)


def check_repository(dg_dir: Path, all_objects: bool = True, progress=None) -> IntegrityReport:
    """Rehash and parse every object, then follow every reference.

    Args:
        all_objects: Check unreferenced objects as well.
        progress: Called with each object ID.
    """
    objects_dir = dg_dir / "objects"
    report = IntegrityReport()
    try:
        roots = root_objects(dg_dir)
    except CorruptIndexError as e:
        report.broken_refs.append(f"Index read failure: {e}")
        roots = {sha: name for name, sha in all_ref_shas(dg_dir).items()}

    stored = odb.all_object_shas(objects_dir)
    if all_objects:
        to_check = set(stored)
    else:
        # A damaged object stops the walk, so it is found below all the same.
        try:
            to_check = set(walk_reachable(objects_dir, roots).shas)
        except ValueError:
            to_check = set(stored)

    links: Dict[str, List[str]] = {}
    for sha in sorted(to_check):
        if progress:
            progress(sha)
        report.checked += 1
        try:
            kind, content = odb.read_raw(objects_dir, sha)  # verifies the hash
            obj = parse_object(kind, content)
        except (ValueError, OSError, KeyError, IndexError) as e:
            report.corrupt[sha] = str(e)
            continue
        links[sha] = _links(kind, obj)
        if isinstance(obj, Commit):
            report.commits[sha] = obj

    shallow = read_shallow(dg_dir)
    partial = bool(get_promisor_remote(dg_dir))
    reached: Set[str] = set()
    for sha, targets in links.items():
        if sha in shallow:
            targets = targets[:1]  # a shallow commit has its tree but no parents
        for target in targets:
            if target not in stored and not partial:
                report.missing.setdefault(target, sha)
    stack = list(roots)
    while stack:
        sha = stack.pop()
        if sha in reached:
            continue
        reached.add(sha)
        stack.extend(links.get(sha, ()))

    for sha, source in roots.items():
        if sha not in stored:
            report.broken_refs.append(_describe(source, sha))
    report.dangling = to_check - reached - set(report.corrupt)
    report.unborn = resolve_head(dg_dir) is None and bool(read_head(dg_dir))
    return report


def _links(kind: str, obj) -> List[str]:
    if kind == "commit":
        return [obj.tree_sha, *obj.parent_shas]
    if kind == "tree":
        return [e.sha for e in obj.entries if not e.is_gitlink]
    if kind == "tag":
        return [obj.target_sha]
    if kind == "delta":
        return [obj.base_sha]
    if kind == "chunked_blob":
        return list(obj.chunk_shas)
    return []


def _describe(source: str, sha: str) -> str:
    if source.startswith("refs/heads/"):
        return f"Branch '{source[11:]}' missing commit {sha[:7]}"
    if source.startswith("index:"):
        return f"Index '{source[6:]}' missing blob {sha[:7]}"
    if source == "HEAD":
        return f"HEAD missing commit {sha[:7]}"
    return f"{source} points to missing object {sha[:7]}"
