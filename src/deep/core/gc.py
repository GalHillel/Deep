"""
deep.core.gc
~~~~~~~~~~~~

Finds objects still in use, packs them, and quarantines the rest.

Rules that keep data safe:

* Everything a user can still reach counts as used: branches, tags, remote
  branches, HEAD, stashes, the index, a merge in progress, ORIG_HEAD, and
  unfinished transactions.
* If a used object is missing or damaged, nothing is removed.
* A new pack is read back and verified before any other copy is deleted.
* Unused objects move to ``.deep/quarantine`` for 14 days, and only once they
  are older than ``prune_expire``, because a running command may have written
  them before it updates a ref.
"""

from __future__ import annotations

import os
import shutil
import time
from pathlib import Path
from typing import Dict, Iterable, List, NamedTuple, Optional, Set, Tuple

from deep.core.config import get_promisor_remote
from deep.core.constants import DEEP_DIR
from deep.core.errors import DeepError
from deep.core.locks import RepositoryLock
from deep.core.refs import all_ref_shas, is_valid_sha, resolve_head
from deep.core.repository import read_pseudo_ref
from deep.core.stash import get_stash_list
from deep.storage import odb
from deep.storage.index import read_index
from deep.storage.objects import Reachable, walk_reachable
from deep.storage.pack import PackWriter, get_pack_store
from deep.storage.txlog import TransactionLog

QUARANTINE_DAYS = 14


def root_objects(dg_dir: Path) -> Dict[str, str]:
    """Every object something points to: ``{sha: what points to it}``."""
    roots: Dict[str, str] = {}

    def add(sha: Optional[str], source: str) -> None:
        if sha and is_valid_sha(sha):
            roots.setdefault(sha, source)

    for name, sha in all_ref_shas(dg_dir).items():
        add(sha, name)
    add(resolve_head(dg_dir), "HEAD")
    for name in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "ORIG_HEAD"):
        add(read_pseudo_ref(dg_dir, name), name)
    for sha in get_stash_list(dg_dir):
        add(sha, "stash")
    for path, entry in read_index(dg_dir).entries.items():
        if entry.mode != "160000":
            add(entry.content_hash, f"index:{path}")
    for record in TransactionLog(dg_dir).get_incomplete():
        add(record.target_object_id, f"transaction {record.tx_id}")
        add(record.previous_commit_sha, f"transaction {record.tx_id}")
    return roots


def mark(dg_dir: Path) -> Reachable:
    """Walk everything in use. ``missing`` lists objects that are not stored.

    In a partial clone, objects the remote still has are not missing.
    """
    roots = root_objects(dg_dir)
    result = walk_reachable(dg_dir / "objects", roots)
    if get_promisor_remote(dg_dir):
        result.missing = {}
    result.missing = {sha: roots.get(sha, source) for sha, source in result.missing.items()}
    return result


def mark_reachable(dg_dir: Path) -> Set[str]:
    """IDs of all objects in use."""
    return set(mark(dg_dir).shas)


class RepackResult(NamedTuple):
    pack_id: Optional[str]  #: ``None`` if there was nothing to do
    packed: int


def _pack_files(dg_dir: Path) -> List[Path]:
    pack_dir = dg_dir / "objects" / "pack"
    return [*pack_dir.glob("pack-*.pack"), *pack_dir.glob("pack-*.idx"), *pack_dir.glob("*.bitmap")]


def repack(dg_dir: Path, used: Optional[Reachable] = None) -> RepackResult:
    """Put all objects in use into one verified pack and drop other copies.

    Unused objects from old packs are written back as loose objects, so that
    the usual age and quarantine rules apply to them.
    """
    objects_dir = dg_dir / "objects"
    with RepositoryLock(dg_dir, timeout=15.0):
        used = used or mark(dg_dir)
        _require_complete(used)
        if not used.shas:
            return RepackResult(None, 0)
        store = get_pack_store(objects_dir)
        store.refresh()
        wanted = set(used.shas)
        loose = wanted & set(odb.iter_loose(objects_dir))
        packed = set(store.all_shas())
        if not loose and packed == wanted and len(store.pack_ids()) == 1:
            return RepackResult(None, len(packed))

        old_files = _pack_files(dg_dir)
        for sha in packed - wanted:
            odb.write_serialized(objects_dir, odb.read_serialized(objects_dir, sha), sha)
        pack_id, _ = PackWriter(dg_dir).create_pack(used.shas, used.paths)  # verifies the new pack

        for path in old_files:
            if path.stem != f"pack-{pack_id}":
                _remove(path)
        store.refresh()
        for sha in loose:
            path = odb.find_loose(objects_dir, sha)
            if path is not None:
                _remove(path)
        _drop_empty_dirs(objects_dir)
        return RepackResult(pack_id, len(used.shas))


def collect_garbage(repo_root: Path, dry_run: bool = False, verbose: bool = False,
                    prune_expire: int = 3600) -> Tuple[int, int]:
    """Pack used objects and quarantine old unused ones.

    Returns:
        ``(unused objects quarantined, objects before)``. With ``dry_run``,
        the first number counts what would be quarantined, whatever its age.
    """
    dg_dir = repo_root / DEEP_DIR
    objects_dir = dg_dir / "objects"
    if not objects_dir.exists():
        return 0, 0

    with RepositoryLock(dg_dir, timeout=15.0):
        used = mark(dg_dir)
        _require_complete(used)
        before = odb.all_object_shas(objects_dir)
        unused = before - set(used.shas)
        if dry_run:
            if verbose:
                for sha in sorted(unused):
                    print(f"Would quarantine: {sha}")
            return len(unused), len(before)

        result = repack(dg_dir, used)
        if verbose and result.pack_id:
            print(f"Compacted {result.packed} objects into pack-{result.pack_id}.pack")
        moved = quarantine(dg_dir, unused, min_age=prune_expire)
        if verbose:
            for sha in moved:
                print(f"Quarantined: {sha}")
            if len(moved) < len(unused):
                print(f"Kept {len(unused) - len(moved)} unused objects younger than {prune_expire}s")
        _expire_quarantine(dg_dir)
        return len(moved), len(before)


def quarantine(dg_dir: Path, shas: Iterable[str], min_age: float = 0, suffix: str = "") -> List[str]:
    """Move loose objects out of the database; returns the ones moved."""
    objects_dir = dg_dir / "objects"
    now = time.time()
    target = dg_dir / "quarantine" / str(int(now))
    moved = []
    for sha in sorted(shas):
        path = odb.find_loose(objects_dir, sha)
        if path is None:
            continue
        try:
            if min_age and now - path.stat().st_mtime < min_age:
                continue
            target.mkdir(parents=True, exist_ok=True)
            shutil.move(str(path), str(target / (sha + suffix)))
        except FileNotFoundError:
            continue
        moved.append(sha)
    _drop_empty_dirs(objects_dir)
    return moved


def _require_complete(used: Reachable) -> None:
    if used.missing:
        sha, source = next(iter(used.missing.items()))
        raise DeepError(f"{len(used.missing)} object(s) in use are missing, for example {sha} "
                        f"(needed by {source}). Nothing was changed. Run 'deep fsck' for details.")


def _expire_quarantine(dg_dir: Path) -> None:
    base = dg_dir / "quarantine"
    if not base.is_dir():
        return
    limit = time.time() - QUARANTINE_DAYS * 24 * 3600
    for directory in base.iterdir():
        if directory.is_dir() and directory.name.isdigit() and int(directory.name) < limit:
            shutil.rmtree(directory, ignore_errors=True)


def _remove(path: Path) -> None:
    """Delete a redundant copy. One that is in use (Windows) stays for next time."""
    try:
        path.unlink()
    except FileNotFoundError:
        pass
    except PermissionError:
        try:
            os.chmod(path, 0o600)
            path.unlink()
        except OSError:
            pass


def _drop_empty_dirs(objects_dir: Path) -> None:
    for root, dirs, files in os.walk(objects_dir, topdown=False):
        if not files and len(Path(root).name) == 2 and Path(root) != objects_dir:
            try:
                os.rmdir(root)
            except OSError:
                pass
