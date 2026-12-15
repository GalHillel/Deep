"""
deep.network.local
~~~~~~~~~~~~~~~~~~

Remotes on this machine: other Deep repositories, and existing Git
repositories, which can be cloned and fetched from but not written to.
"""

from __future__ import annotations

import configparser
import mmap
import re
from pathlib import Path
from typing import Iterable, Iterator, Optional, Tuple

from deep.core.constants import DEEP_DIR
from deep.core.errors import DeepError
from deep.network.negotiation import check_complete, objects_to_send, recent_commits, update_shallow
from deep.network.smart_protocol import RemoteRefs
from deep.network.transport import TransportError, local_path
from deep.objects.packfile import Packfile
from deep.storage import odb
from deep.storage.objects import Commit, get_reachable_objects, read_shallow
from deep.storage.pack import PackWriter, store_objects


def mark_shallow(objects_dir: Path, tips: Iterable[str]) -> None:
    """After a depth-limited fetch, record where the history now ends."""
    from deep.core.dag import CommitDag
    edge = []
    for sha in CommitDag(objects_dir.parent).walk(tips):
        if not odb.has_object(objects_dir, sha):
            continue
        kind, content = odb.read_raw(objects_dir, sha)
        if kind == "commit" and any(not odb.has_object(objects_dir, p)
                                    for p in Commit.from_content(content).parent_shas):
            edge.append(sha)
    update_shallow(objects_dir.parent, edge)


def receive_ref(dg_dir: Path, ref: str, old_sha: str, new_sha: str) -> None:
    """Apply a pushed reference update to this repository.

    The update only happens if the reference still has the value the sender
    saw. A branch that is checked out moves together with its files, and only
    if the working directory is clean. The caller holds no locks.

    Raises:
        DeepError: the update is refused; nothing was changed.
    """
    from deep.core.refs import create_tag, delete_branch, delete_tag, get_branch, get_tag
    from deep.core.refs import get_current_branch, update_branch_cas
    from deep.core.repository import switch_to_commit
    from deep.core.status import compute_status
    from deep.storage.index import read_index_no_lock
    from deep.storage.transaction import TransactionManager

    objects_dir = dg_dir / "objects"
    kind, _, name = ref.partition("/")[2].partition("/")
    if not ref.startswith("refs/") or kind not in ("heads", "tags") or not name:
        raise DeepError(f"Only branches and tags can be pushed, not '{ref}'")
    with TransactionManager(dg_dir) as tx:
        current = (get_branch if kind == "heads" else get_tag)(dg_dir, name)
        if (current or odb.NULL_SHA) != old_sha:
            raise DeepError(f"{ref} changed in the meantime; fetch and try again")
        if kind == "tags":
            if current:
                delete_tag(dg_dir, name)
            if new_sha != odb.NULL_SHA:
                create_tag(dg_dir, name, new_sha)
            return
        if new_sha == odb.NULL_SHA:
            delete_branch(dg_dir, name)
            return
        if odb.read_raw(objects_dir, new_sha)[0] != "commit":
            raise DeepError(f"{ref} must point to a commit")
        bare = dg_dir.name != DEEP_DIR
        if not bare and get_current_branch(dg_dir) == name:
            if compute_status(dg_dir.parent, index=read_index_no_lock(dg_dir)).is_dirty:
                raise DeepError(f"'{name}' is checked out there with uncommitted changes")
            switch_to_commit(dg_dir.parent, tx, "receive-push", new_sha, details=f"push to {ref}")
            return
        tx.begin("receive-push", details=f"push to {ref}", target_object_id=new_sha,
                 branch_ref=ref, previous_commit_sha=current or "")
        update_branch_cas(dg_dir, name, expected_sha=current, new_sha=new_sha)
        tx.commit()


def list_refs(dg_dir: Path) -> RemoteRefs:
    """Branches, tags and HEAD of a Deep repository, as a server lists them."""
    from deep.core.refs import all_ref_shas, get_current_branch, resolve_head
    refs = RemoteRefs({name: sha for name, sha in all_ref_shas(dg_dir).items()
                       if name.startswith(("refs/heads/", "refs/tags/"))})
    head = resolve_head(dg_dir)
    if head:
        refs["HEAD"] = head
    branch = get_current_branch(dg_dir)
    if branch:
        refs.head_ref = f"refs/heads/{branch}"
    return refs


class LocalClient:
    """Another Deep repository on this machine."""

    def __init__(self, url: str):
        self.url = url
        self.repo_root = Path(local_path(url)).resolve()
        if not self.repo_root.exists():
            raise TransportError(f"there is no repository at {self.repo_root}")
        bare = (self.repo_root / "objects").is_dir() and (self.repo_root / "HEAD").is_file()
        self.dg_dir = self.repo_root if bare else self.repo_root / DEEP_DIR
        if not self.dg_dir.is_dir():
            raise FileNotFoundError(f"Not a Deep or Git repository: {self.repo_root}")

    def connect(self) -> None:
        """Nothing to connect to; here for symmetry."""

    disconnect = connect

    def ls_remote(self) -> RemoteRefs:
        return list_refs(self.dg_dir)

    ls_refs = ls_remote

    def clone(self, objects_dir: Path, depth: Optional[int] = None, filter_spec: Optional[str] = None,
              shallow_since: Optional[int] = None) -> Tuple[RemoteRefs, Optional[str]]:
        refs = self.ls_remote()
        self.fetch(objects_dir, set(refs.values()), [], depth, filter_spec, shallow_since)
        return refs, refs.default_branch()

    def fetch(self, objects_dir: Path, want_shas: Optional[Iterable[str]] = None,
              have_shas: Optional[Iterable[str]] = None, depth: Optional[int] = None,
              filter_spec: Optional[str] = None, shallow_since: Optional[int] = None) -> int:
        source = self.dg_dir / "objects"
        wants = [want_shas] if isinstance(want_shas, str) else list(
            want_shas if want_shas is not None else self.ls_remote().values())
        limited = depth is not None or shallow_since is not None
        if limited or filter_spec:
            shas = get_reachable_objects(source, wants, depth, filter_spec, shallow_since)
        else:
            haves = recent_commits(objects_dir.parent) if have_shas is None else have_shas
            shas = objects_to_send(source, wants, haves)
        shas = [sha for sha in shas if not odb.has_object(objects_dir, sha)]
        store_objects(objects_dir, len(shas), (odb.read_serialized(source, sha) for sha in shas))
        if read_shallow(self.dg_dir):
            update_shallow(objects_dir.parent, read_shallow(self.dg_dir))
        if limited:
            mark_shallow(objects_dir, wants)
        return len(shas)

    def push(self, objects_dir: Path, ref: str, old_sha: str, new_sha: str) -> str:
        target = self.dg_dir / "objects"
        if new_sha != odb.NULL_SHA:
            shas = [sha for sha in objects_to_send(objects_dir, [new_sha], self.ls_remote().values())
                    if not odb.has_object(target, sha)]
            store_objects(target, len(shas), (odb.read_serialized(objects_dir, sha) for sha in shas))
        receive_ref(self.dg_dir, ref, old_sha, new_sha)
        return "ok"


# ── Git repositories ─────────────────────────────────────────────────

def find_git_dir(path: Path) -> Optional[Path]:
    """The Git directory of a working copy, a linked worktree or a bare repository."""
    dot_git = path / ".git"
    if dot_git.is_file():
        target = dot_git.read_text(encoding="utf-8").partition("gitdir:")[2].strip()
        return (path / target).resolve() if target else None
    if dot_git.is_dir():
        return dot_git
    if (path / "packed-refs").is_file() or (path / "info").is_dir() and (path / "objects" / "info").is_dir():
        return path  # bare
    return None


class GitDirClient:
    """A Git repository on this machine, read without the help of Git.

    Moves a project to Deep with its complete history. Nothing in the Git
    repository is changed.
    """

    def __init__(self, git_dir: Path):
        self.git_dir = git_dir
        common = git_dir / "commondir"
        self.common = (git_dir / common.read_text(encoding="utf-8").strip()).resolve() if common.is_file() else git_dir
        config = configparser.RawConfigParser(strict=False, allow_no_value=True)
        try:
            # Git indents options, which configparser takes for continuations.
            lines = (self.common / "config").read_text(encoding="utf-8", errors="replace").splitlines()
            config.read_string("\n".join(line.strip() for line in lines))
        except (OSError, configparser.Error):
            pass
        for option in ("objectformat", "refstorage"):
            value = config.get("extensions", option, fallback=None)
            if value not in (None, "sha1", "files"):
                raise DeepError(f"Git repositories with {option} = {value} are not supported")

    def connect(self) -> None:
        """Nothing to connect to; here for symmetry."""

    disconnect = connect

    def ls_remote(self) -> RemoteRefs:
        refs = RemoteRefs()
        packed = self.common / "packed-refs"
        if packed.is_file():
            for line in packed.read_text(encoding="utf-8").splitlines():
                m = re.fullmatch(r"([0-9a-f]{40}) (refs/(?:heads|tags)/.+)", line)
                if m:
                    refs[m.group(2)] = m.group(1)
        for kind in ("heads", "tags"):
            root = self.common / "refs" / kind
            for path in sorted(root.rglob("*")):
                if path.is_file() and not path.name.endswith(".lock"):
                    value = path.read_text(encoding="utf-8").strip()
                    if odb.SHA_RE.match(value):
                        refs[path.relative_to(self.common).as_posix()] = value
        head = (self.git_dir / "HEAD").read_text(encoding="utf-8").strip()
        if head.startswith("ref: "):
            refs.head_ref = head[5:]
            head = refs.get(head[5:], "")
        if head:
            refs["HEAD"] = head
        return refs

    ls_refs = ls_remote

    def _object_dirs(self) -> Iterator[Path]:
        """The object directory and those it borrows objects from."""
        pending, seen = [self.common / "objects"], set()
        while pending:
            path = pending.pop()
            if path in seen:
                continue
            seen.add(path)
            yield path
            alternates = path / "info" / "alternates"
            if alternates.is_file():
                pending += [(path / line).resolve() for line in alternates.read_text(encoding="utf-8").splitlines()
                            if line and not line.startswith("#")]

    def clone(self, objects_dir: Path, depth: Optional[int] = None, filter_spec: Optional[str] = None,
              shallow_since: Optional[int] = None) -> Tuple[RemoteRefs, Optional[str]]:
        refs = self.ls_remote()
        self.fetch(objects_dir, set(refs.values()), [], depth, filter_spec, shallow_since)
        return refs, refs.default_branch()

    def fetch(self, objects_dir: Path, want_shas: Optional[Iterable[str]] = None,
              have_shas: Optional[Iterable[str]] = None, depth: Optional[int] = None,
              filter_spec: Optional[str] = None, shallow_since: Optional[int] = None) -> int:
        """Copy all objects that are missing here; return their number."""
        if depth is not None or filter_spec or shallow_since is not None:
            raise DeepError("A local Git repository can only be cloned completely")
        wants = [want_shas] if isinstance(want_shas, str) else list(
            want_shas if want_shas is not None else self.ls_remote().values())
        if not wants or all(odb.has_object(objects_dir, sha) for sha in wants):
            return 0
        total = 0
        for source in self._object_dirs():
            for path in sorted((source / "pack").glob("*.pack")):
                total += self._import_pack(path, objects_dir)
            loose = [sha for sha in odb.iter_loose(source) if not odb.has_object(objects_dir, sha)]
            total += store_objects(objects_dir, len(loose), (odb.read_loose(source, sha) for sha in loose))
        shallow = self.common / "shallow"
        if shallow.is_file():
            update_shallow(objects_dir.parent, shallow.read_text(encoding="ascii").split())
        check_complete(objects_dir, wants, [])
        return total

    @staticmethod
    def _import_pack(path: Path, objects_dir: Path) -> int:
        with open(path, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as data:
            pack = Packfile(data)
            try:
                objects = ((sha, odb.encode(kind, content)) for _, sha, kind, content in pack.objects())
                if not any(odb.iter_loose(objects_dir)) and not odb.all_object_shas(objects_dir):
                    PackWriter(objects_dir.parent).add_objects(pack.count, (raw for _, raw in objects))
                    return pack.count
                new = 0
                for sha, raw in objects:
                    if not odb.has_object(objects_dir, sha):
                        odb.write_serialized(objects_dir, raw, sha)
                        new += 1
                return new
            finally:
                pack.close()

    def push(self, objects_dir: Path, ref: str, old_sha: str, new_sha: str) -> str:
        raise DeepError("Deep does not write into local Git repositories. "
                        "Push to the hosted repository and pull it with Git.")
