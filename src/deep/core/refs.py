"""
deep.core.refs
~~~~~~~~~~~~~~

References: HEAD, branches, remote-tracking branches and tags, plus the
revision syntax (``main~2``, ``HEAD^2``, ``origin/main``, short IDs).

A reference is a small text file below ``.deep/refs``. Every update takes the
lock file of that reference and replaces the file atomically.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from deep.core.locks import BaseLock
from deep.utils.utils import AtomicWriter, DeepError

_INVALID_REF_CHARS = re.compile(r"[\x00-\x20\x7f~^:?*\[\\]")
_FULL_SHA = re.compile(r"[0-9a-f]{40}")
_PSEUDO_REFS = ("ORIG_HEAD", "MERGE_HEAD", "FETCH_HEAD", "REBASE_HEAD",
                "CHERRY_PICK_HEAD", "REVERT_HEAD")


class AmbiguousRevisionError(DeepError):
    """A short object ID matches more than one object."""


def validate_ref_name(name: str) -> None:
    """Apply Git's reference name rules, which also rule out path traversal.

    Raises:
        ValueError: If the name is not a valid branch or tag name.
    """
    if not name:
        raise ValueError("Reference name cannot be empty")
    problem = None
    if ".." in name:
        problem = "cannot contain '..'"
    elif name.startswith("/"):
        problem = "cannot start with '/'"
    elif name.endswith("/"):
        problem = "cannot end with '/'"
    elif "//" in name:
        problem = "cannot contain '//'"
    elif name.startswith("-"):
        problem = "cannot start with '-'"
    elif _INVALID_REF_CHARS.search(name) or "@{" in name or name == "@":
        problem = "contains invalid characters"
    elif name.endswith("."):
        problem = "cannot end with '.'"
    elif any(part.startswith(".") for part in name.split("/")):
        problem = "cannot have a component starting with '.'"
    elif any(part.endswith(".lock") for part in name.split("/")):
        problem = "cannot end with '.lock'"
    if problem:
        raise ValueError(f"Reference name {problem}: {name!r}")


def is_valid_sha(s: Any) -> bool:
    """Whether ``s`` looks like a full or abbreviated object ID."""
    return isinstance(s, str) and bool(re.fullmatch(r"[0-9a-f]{7,64}", s.lower()))


# ── Files ────────────────────────────────────────────────────────────

def _read_ref(path: Path) -> Optional[str]:
    try:
        return path.read_text(encoding="utf-8").strip() or None
    except (FileNotFoundError, NotADirectoryError, IsADirectoryError):
        return None
    except PermissionError:
        if path.is_dir():
            return None
        raise


def _lock(path: Path) -> BaseLock:
    return BaseLock(path.with_name(path.name + ".lock"), timeout=10.0)


def _write_ref(dg_dir: Path, path: Path, value: str) -> None:
    """Replace a reference file; the caller holds its lock."""
    root = dg_dir / "refs"
    for parent in path.parents:
        if parent == root:
            break
        if parent.is_file():
            raise DeepError(f"cannot create '{path.relative_to(root).as_posix()}': "
                            f"'{parent.relative_to(root).as_posix()}' exists")
    if path.is_dir():
        _remove_empty_dirs(path)
        if path.is_dir():
            raise DeepError(f"cannot create '{path.relative_to(root).as_posix()}': "
                            "references below that name exist")
    with AtomicWriter(path, mode="w") as f:
        f.write(value + "\n")


def _remove_empty_dirs(path: Path) -> None:
    for child in path.iterdir():
        if child.is_dir():
            _remove_empty_dirs(child)
    try:
        path.rmdir()
    except OSError:
        pass


def _delete_ref(dg_dir: Path, path: Path) -> bool:
    """Delete a reference and the directories it leaves empty."""
    if not path.is_file():
        return False
    with _lock(path):
        if not path.is_file():
            return False
        path.unlink()
    parent = path.parent
    while parent.parent != dg_dir / "refs" and parent != dg_dir / "refs":
        try:
            parent.rmdir()
        except OSError:
            break
        parent = parent.parent
    return True


def _list_refs(root: Path) -> List[str]:
    if not root.is_dir():
        return []
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*")
                  if p.is_file() and not p.name.endswith(".lock") and not p.name.startswith("."))


# ── HEAD ─────────────────────────────────────────────────────────────

def read_head(dg_dir: Path) -> str:
    """Raw HEAD value: ``ref: refs/heads/<branch>`` or a commit ID."""
    return (dg_dir / "HEAD").read_text(encoding="utf-8").strip()


def head_is_symbolic(dg_dir: Path) -> bool:
    return read_head(dg_dir).startswith("ref:")


def get_current_branch(dg_dir: Path) -> Optional[str]:
    """Name of the current branch, or ``None`` if HEAD is detached."""
    raw = read_head(dg_dir)
    if not raw.startswith("ref:"):
        return None
    ref = raw[4:].strip()
    return ref[len("refs/heads/"):] if ref.startswith("refs/heads/") else ref.rsplit("/", 1)[-1]


def resolve_head(dg_dir: Path) -> Optional[str]:
    """Commit ID of HEAD, or ``None`` before the first commit."""
    raw = read_head(dg_dir)
    if raw.startswith("ref:"):
        return _read_ref(dg_dir / raw[4:].strip())
    return raw or None


def update_head_no_lock(dg_dir: Path, value: str) -> None:
    """Update HEAD; the caller holds the repository lock."""
    with AtomicWriter(dg_dir / "HEAD", mode="w") as f:
        f.write(value + "\n")


def update_head(dg_dir: Path, value: str) -> None:
    """Set HEAD to ``ref: refs/heads/<branch>`` or to a commit ID (detached)."""
    with _lock(dg_dir / "HEAD"):
        update_head_no_lock(dg_dir, value)


def write_head(dg_dir: Path, ref: str) -> None:
    """Set HEAD to a branch name or a full commit ID."""
    update_head(dg_dir, ref.lower() if _FULL_SHA.fullmatch(ref.lower()) else f"ref: refs/heads/{ref}")


# ── Revisions ────────────────────────────────────────────────────────

def resolve_revision(dg_dir: Path, revision: str) -> Optional[str]:
    """Resolve a revision to an object ID, or ``None`` if there is no match.

    Accepts ``HEAD`` (or ``@``), branches, tags, ``<remote>/<branch>``, full
    ``refs/...`` names and object IDs of at least 4 characters, each followed
    by any number of ``~n`` (n-th first-parent ancestor), ``^n`` (n-th
    parent) and ``^{commit}`` / ``^{tree}`` suffixes.

    Raises:
        AmbiguousRevisionError: A short ID matches several objects.
    """
    if not revision:
        return None
    match = re.fullmatch(r"(.*?)((?:~\d*|\^\d*|\^\{\w*\})*)", revision)
    if not match or not match.group(1):
        return None
    base, suffix = match.groups()
    sha = _resolve_base(dg_dir, base)
    for op in re.findall(r"~\d*|\^\{\w*\}|\^\d*", suffix):
        if sha is None:
            return None
        sha = _apply_suffix(dg_dir, sha, op)
    return sha


def _resolve_base(dg_dir: Path, name: str) -> Optional[str]:
    if name in ("HEAD", "@"):
        return resolve_head(dg_dir)
    if name in _PSEUDO_REFS:
        content = _read_ref(dg_dir / name)
        return content.split()[0] if content else None
    if _FULL_SHA.fullmatch(name.lower()):
        return name.lower()
    try:
        validate_ref_name(name)
    except ValueError:
        return None
    if name.startswith("refs/"):
        return _read_ref(dg_dir / name)
    for root in ("heads", "tags", "remotes"):
        sha = _read_ref(dg_dir / "refs" / root / name)
        if sha and not sha.startswith("ref:"):
            return sha
    if re.fullmatch(r"[0-9a-fA-F]{4,39}", name):
        from deep.storage.odb import find_by_prefix
        found = find_by_prefix(dg_dir / "objects", name.lower())
        if len(found) > 1:
            found = _only_commits(dg_dir, found) or found
        if len(found) > 1:
            raise AmbiguousRevisionError(
                f"short ID '{name}' is ambiguous: " + ", ".join(s[:12] for s in sorted(found)[:5]))
        return found[0] if found else None
    return None


def _only_commits(dg_dir: Path, shas: List[str]) -> List[str]:
    from deep.storage import odb
    return [s for s in shas if odb.read_raw(dg_dir / "objects", s)[0] == "commit"]


def _apply_suffix(dg_dir: Path, sha: str, op: str) -> Optional[str]:
    from deep.storage.objects import Commit, Tag, read_object
    objects_dir = dg_dir / "objects"

    def peel(start: str):
        obj = read_object(objects_dir, start)
        while isinstance(obj, Tag):
            start = obj.target_sha
            obj = read_object(objects_dir, start)
        return start, obj

    try:
        sha, obj = peel(sha)
        if op.startswith("^{"):
            if op in ("^{}", "^{object}"):
                return sha
            if op == "^{tree}":
                return obj.tree_sha if isinstance(obj, Commit) else (sha if obj.OBJ_TYPE == "tree" else None)
            return sha if op == f"^{{{obj.OBJ_TYPE}}}" else None
        n = int(op[1:]) if len(op) > 1 else 1
        if op[0] == "^":
            if n == 0:
                return sha
            return obj.parent_shas[n - 1] if isinstance(obj, Commit) and n <= len(obj.parent_shas) else None
        for _ in range(n):
            if not isinstance(obj, Commit) or not obj.parent_shas:
                return None
            sha, obj = peel(obj.parent_shas[0])
        return sha
    except (FileNotFoundError, ValueError):
        return None


def resolve_commit(dg_dir: Path, revision: str) -> str:
    """Resolve a revision to a commit ID, following annotated tags.

    Raises:
        DeepError: If nothing matches or the object is not a commit.
    """
    sha = resolve_revision(dg_dir, revision)
    if sha is None:
        raise DeepError(f"'{revision}' does not match any commit, branch or tag")
    commit = _apply_suffix(dg_dir, sha, "^{commit}")
    if commit is None:
        raise DeepError(f"'{revision}' does not name a commit in this repository")
    return commit


# ── Branches ─────────────────────────────────────────────────────────

def _branch_path(dg_dir: Path, name: str) -> Path:
    return dg_dir / "refs" / "heads" / name


def list_branches(dg_dir: Path) -> List[str]:
    """Sorted branch names, including nested ones such as ``feature/new``."""
    return _list_refs(dg_dir / "refs" / "heads")


get_all_branches = list_branches


def get_branch(dg_dir: Path, name: Optional[str]) -> Optional[str]:
    """Commit ID a branch points to, or ``None`` if it does not exist."""
    if not name:
        return None
    try:
        validate_ref_name(name)
    except ValueError:
        return None
    sha = _read_ref(_branch_path(dg_dir, name))
    return sha if is_valid_sha(sha) else None


def update_branch_no_lock(dg_dir: Path, name: str, commit_sha: str) -> None:
    """Update a branch; the caller holds the branch lock."""
    if not name:
        return  # detached HEAD
    validate_ref_name(name)
    _write_ref(dg_dir, _branch_path(dg_dir, name), commit_sha)


def update_branch(dg_dir: Path, name: str, commit_sha: str) -> None:
    """Create a branch or move it to ``commit_sha``."""
    validate_ref_name(name)
    with _lock(_branch_path(dg_dir, name)):
        update_branch_no_lock(dg_dir, name, commit_sha)


class StaleRefError(Exception):
    """A branch no longer points where :func:`update_branch_cas` expected."""

    def __init__(self, name: str, expected: Optional[str], actual: Optional[str]):
        super().__init__(f"ref {name!r} expected {expected!r} but observed {actual!r}")
        self.name = name
        self.expected = expected
        self.actual = actual


def update_branch_cas(dg_dir: Path, name: str, *, expected_sha: Optional[str], new_sha: str) -> None:
    """Move a branch only if it still points to ``expected_sha``.

    The check runs under the branch lock, so of two pushes based on the same
    old value exactly one succeeds. ``None`` means the branch must not exist.

    Raises:
        StaleRefError: The branch has moved meanwhile.
    """
    validate_ref_name(name)
    with _lock(_branch_path(dg_dir, name)):
        actual = get_branch(dg_dir, name)
        if expected_sha != actual:
            raise StaleRefError(name=name, expected=expected_sha, actual=actual)
        update_branch_no_lock(dg_dir, name, new_sha)


def delete_branch(dg_dir: Path, name: str) -> None:
    """Delete a branch.

    Raises:
        ValueError: The name is invalid or the branch is checked out.
        FileNotFoundError: The branch does not exist.
    """
    validate_ref_name(name)
    if get_current_branch(dg_dir) == name:
        raise ValueError(f"Cannot delete the currently checked-out branch {name!r}")
    if not _delete_ref(dg_dir, _branch_path(dg_dir, name)):
        raise FileNotFoundError(f"Branch {name!r} does not exist")


# ── Remote-tracking branches ─────────────────────────────────────────

def _remote_ref_path(dg_dir: Path, remote: str, branch: str) -> Path:
    validate_ref_name(branch)
    safe_remote = re.sub(r"[:/\\]", "_", remote)
    if safe_remote in ("", ".", ".."):
        raise ValueError(f"Invalid remote name: {remote!r}")
    return dg_dir / "refs" / "remotes" / safe_remote / branch


def get_remote_ref(dg_dir: Path, remote: str, branch: str) -> Optional[str]:
    """Last known commit of a branch on a remote."""
    return _read_ref(_remote_ref_path(dg_dir, remote, branch))


def update_remote_ref(dg_dir: Path, remote: str, branch: str, commit_sha: str) -> None:
    path = _remote_ref_path(dg_dir, remote, branch)
    with _lock(path):
        _write_ref(dg_dir, path, commit_sha)


def delete_remote_ref(dg_dir: Path, remote: str, branch: str) -> bool:
    return _delete_ref(dg_dir, _remote_ref_path(dg_dir, remote, branch))


def list_remote_branches(dg_dir: Path) -> Dict[str, List[str]]:
    """Branch names by remote."""
    root = dg_dir / "refs" / "remotes"
    if not root.is_dir():
        return {}
    found = {p.name: _list_refs(p) for p in sorted(root.iterdir()) if p.is_dir()}
    return {remote: branches for remote, branches in found.items() if branches}


# ── Tags ─────────────────────────────────────────────────────────────

def _tag_path(dg_dir: Path, name: str) -> Path:
    return dg_dir / "refs" / "tags" / name


def list_tags(dg_dir: Path) -> List[str]:
    return _list_refs(dg_dir / "refs" / "tags")


def get_tag(dg_dir: Path, name: Optional[str]) -> Optional[str]:
    """Object a tag points to: a commit, or a tag object if annotated."""
    if not name:
        return None
    try:
        validate_ref_name(name)
    except ValueError:
        return None
    return _read_ref(_tag_path(dg_dir, name))


def create_tag(dg_dir: Path, name: str, sha: str) -> None:
    """Create a tag.

    Raises:
        FileExistsError: The tag exists; tags never move silently.
        ValueError: The name is invalid.
    """
    validate_ref_name(name)
    path = _tag_path(dg_dir, name)
    with _lock(path):
        if path.is_file():
            raise FileExistsError(f"Tag '{name}' already exists")
        _write_ref(dg_dir, path, sha)


def delete_tag(dg_dir: Path, name: str) -> None:
    """Delete a tag. Raises ``FileNotFoundError`` if it does not exist."""
    validate_ref_name(name)
    if not _delete_ref(dg_dir, _tag_path(dg_dir, name)):
        raise FileNotFoundError(f"Tag '{name}' not found")


def all_ref_shas(dg_dir: Path) -> Dict[str, str]:
    """Every reference with the object it points to, by full name."""
    refs = {f"refs/{name}": _read_ref(dg_dir / "refs" / name) for name in _list_refs(dg_dir / "refs")}
    return {name: sha for name, sha in refs.items() if sha and _FULL_SHA.fullmatch(sha)}


# ── History ──────────────────────────────────────────────────────────

def find_merge_base(dg_dir: Path, sha1: str, sha2: str) -> Optional[str]:
    """Best common ancestor of two commits, or ``None`` if unrelated."""
    from deep.core.dag import CommitDag
    bases = CommitDag(dg_dir).merge_bases(sha1, sha2)
    return bases[0] if bases else None


def is_ancestor(objects_dir: Path, ancestor_sha: Optional[str], tip_sha: str) -> bool:
    """Whether ``ancestor_sha`` is reachable from ``tip_sha``."""
    if not ancestor_sha:
        return True  # an empty history precedes everything
    from deep.core.dag import CommitDag
    return CommitDag(objects_dir.parent).is_ancestor(ancestor_sha, tip_sha)


def log_history(dg_dir: Path, start_sha: Optional[str] = None,
                max_count: Optional[int] = None) -> List[str]:
    """Commits reachable from ``start_sha`` (default HEAD), newest first."""
    from itertools import islice
    from deep.core.dag import CommitDag
    start_sha = start_sha or resolve_head(dg_dir)
    if not start_sha:
        return []
    return list(islice(CommitDag(dg_dir).walk([start_sha]), max_count))


def get_commit_decorations(dg_dir: Path) -> Dict[str, List[str]]:
    """Labels for ``log``: ``{commit: ['HEAD -> main', 'tag: v1']}``."""
    decorations: Dict[str, List[str]] = {}
    current = get_current_branch(dg_dir)
    for name in list_branches(dg_dir):
        sha = get_branch(dg_dir, name)
        if sha:
            decorations.setdefault(sha, []).append(f"HEAD -> {name}" if name == current else name)
    for remote, branches in list_remote_branches(dg_dir).items():
        for branch in branches:
            sha = _read_ref(dg_dir / "refs" / "remotes" / remote / branch)
            if is_valid_sha(sha):
                decorations.setdefault(sha, []).append(f"{remote}/{branch}")
    for name in list_tags(dg_dir):
        sha = get_tag(dg_dir, name)
        target = _apply_suffix(dg_dir, sha, "^{}") if sha else None
        if target:
            decorations.setdefault(target, []).append(f"tag: {name}")
    if not current:
        head = resolve_head(dg_dir)
        if head:
            decorations.setdefault(head, []).insert(0, "HEAD")
    for labels in decorations.values():
        labels.sort(key=lambda label: not label.startswith("HEAD"))
    return decorations
