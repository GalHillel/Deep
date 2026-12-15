"""
deep.network.negotiation
~~~~~~~~~~~~~~~~~~~~~~~~

Deciding which objects have to travel between two repositories.
"""

from __future__ import annotations

from itertools import islice
from pathlib import Path
from typing import Iterable, List, Set

from deep.core.dag import CommitDag
from deep.core.errors import DeepError
from deep.storage import odb
from deep.storage.objects import Commit, Tag, Tree, read_shallow

#: How much history to offer a server when looking for common commits.
MAX_HAVES = 256


def _peel(objects_dir: Path, sha: str) -> List[str]:
    """The object and, for annotated tags, the chain of objects it points to."""
    chain = [sha]
    kind, content = odb.read_raw(objects_dir, sha)
    while kind == "tag":
        chain.append(Tag.from_content(content).target_sha)
        kind, content = odb.read_raw(objects_dir, chain[-1])
    return chain


def _commits(objects_dir: Path, shas: Iterable[str]) -> Set[str]:
    """Commits that the given references lead to, as far as they exist here."""
    found = set()
    for sha in set(shas):
        try:
            target = _peel(objects_dir, sha)[-1]
            if odb.read_raw(objects_dir, target)[0] == "commit":
                found.add(target)
        except (FileNotFoundError, ValueError):
            continue
    return found


def recent_commits(dg_dir: Path, limit: int = MAX_HAVES) -> List[str]:
    """All reference tips and the most recent commits behind them."""
    from deep.core.refs import all_ref_shas, resolve_head
    tips = _commits(dg_dir / "objects", [*all_ref_shas(dg_dir).values(), resolve_head(dg_dir) or odb.NULL_SHA])
    return list(dict.fromkeys([*sorted(tips), *islice(CommitDag(dg_dir).walk(tips), limit)]))


def objects_to_send(objects_dir: Path, wants: Iterable[str], haves: Iterable[str]) -> List[str]:
    """Objects that a repository with ``haves`` needs to also have ``wants``.

    Like Git, this compares the new commits with the trees at the edge of the
    common history, so unchanged files are neither read nor sent.

    Raises:
        DeepError: an object that has to be sent is missing here.
    """
    dag = CommitDag(objects_dir.parent)
    common = dag.ancestors(_commits(objects_dir, haves))
    seen: Set[str] = set()
    out: List[str] = []

    def add_tree(root: str, collect: bool) -> None:
        stack = [(root, True)]
        while stack:
            sha, is_tree = stack.pop()
            if sha in seen:
                continue
            seen.add(sha)
            if collect:
                out.append(sha)
            if is_tree:
                try:
                    content = odb.read_raw(objects_dir, sha)[1]
                except FileNotFoundError:
                    if collect:
                        raise
                    continue
                stack.extend((e.sha, e.is_tree) for e in Tree.from_content(content).entries if not e.is_gitlink)
            elif collect and not odb.has_object(objects_dir, sha):
                raise odb.ObjectNotFoundError(sha)

    try:
        tips = []
        for sha in wants:
            *tags, target = _peel(objects_dir, sha)
            out.extend(t for t in tags if t not in seen)
            seen.update(tags)
            kind = odb.read_raw(objects_dir, target)[0]
            if kind == "commit":
                tips.append(target)
            elif kind == "tree":
                add_tree(target, True)
            elif target not in seen:
                seen.add(target)
                out.append(target)
        shallow = read_shallow(objects_dir.parent)
        new = list(dag.walk(tips, exclude=common))
        commits = {sha: Commit.from_content(odb.read_raw(objects_dir, sha)[1]) for sha in new}
        for sha, commit in commits.items():
            for parent in commit.parent_shas:
                if parent in common and sha not in shallow:
                    add_tree(Commit.from_content(odb.read_raw(objects_dir, parent)[1]).tree_sha, False)
        for sha in reversed(new):
            out.append(sha)
            add_tree(commits[sha].tree_sha, True)
    except FileNotFoundError as exc:
        raise DeepError(f"Cannot send the history, an object is missing here: {exc}") from None
    return out


def check_complete(objects_dir: Path, tips: Iterable[str], known: Iterable[str]) -> None:
    """Make sure that everything new behind ``tips`` has really arrived."""
    try:
        objects_to_send(objects_dir, tips, known)
    except DeepError as exc:
        raise DeepError(f"The transfer is incomplete. {exc}") from None


def update_shallow(dg_dir: Path, add: Iterable[str], remove: Iterable[str] = ()) -> None:
    """Record at which commits the history of a shallow clone ends."""
    from deep.utils.utils import AtomicWriter
    shallow = (read_shallow(dg_dir) | set(add)) - set(remove)
    path = dg_dir / "shallow"
    if shallow:
        with AtomicWriter(path, mode="w") as aw:
            aw.write("".join(f"{sha}\n" for sha in sorted(shallow)))
    else:
        path.unlink(missing_ok=True)
