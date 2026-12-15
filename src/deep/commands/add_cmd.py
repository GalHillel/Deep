"""
deep.commands.add_cmd
~~~~~~~~~~~~~~~~~~~~~
Deep ``add`` command implementation.
"""

from __future__ import annotations

import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Iterable, List, Optional, Set, Tuple

from deep.core.constants import DEEP_DIR
from deep.core.errors import DeepCLIException
from deep.core.ignore import IgnoreEngine
from deep.core.repository import find_repo
from deep.core.status import list_working_files
from deep.core.worktree import (GITLINK, check_paths, entry_matches, file_mode, lstat, read_file)
from deep.storage import odb
from deep.storage.index import (DeepIndex, add_multiple_to_index, mode_to_flags, read_index,
                                remove_multiple_from_index)

StagedFile = Tuple[str, str, int, int, int]  #: path, blob ID, size, mtime_ns, flags


def stage_files(repo_root: Path, index: DeepIndex, paths: Iterable[str]) -> List[StagedFile]:
    """Store changed files as blobs; returns index records for them.

    The stat data is taken before the content is read. If the file changes
    in between, the record looks outdated and the file is hashed again.
    """
    objects_dir = repo_root / DEEP_DIR / "objects"

    def stage(path: str) -> Optional[StagedFile]:
        entry = index.entries.get(path)
        if entry is not None and not entry.conflicted:
            if entry.mode == GITLINK:
                return None  # a Git submodule: Deep keeps the recorded commit
            if entry_matches(repo_root, path, entry, index):
                return None
        full = repo_root / path
        st = os.lstat(full)
        mode = file_mode(st, entry.mode if entry else "100644")
        sha = odb.write_raw(objects_dir, "blob", read_file(full, st))
        return path, sha, st.st_size, st.st_mtime_ns, mode_to_flags(mode)

    items = list(paths)
    check_paths(p for p in items if p not in index.entries)
    if len(items) < 8:
        staged = list(map(stage, items))
    else:
        with ThreadPoolExecutor(max_workers=min(os.cpu_count() or 4, 16)) as pool:
            staged = list(pool.map(stage, items))
    return [record for record in staged if record]


def _relative(repo_root: Path, argument: str) -> str:
    """Path relative to the repository root; ``""`` for the root itself.

    The last component is not resolved, so a symlink is added as a link.
    """
    full = Path(os.path.abspath(argument))
    if full != repo_root:
        full = full.parent.resolve() / full.name
    try:
        rel = full.relative_to(repo_root).as_posix()
    except ValueError:
        raise _fail(f"{argument} is outside repository")
    if rel == ".":
        return ""
    if rel.split("/")[0].lower() in (DEEP_DIR, ".git"):
        raise _fail(f"{argument} is repository metadata")
    return rel


def _fail(message: str) -> DeepCLIException:
    print(f"Deep: error: {message}", file=sys.stderr)
    return DeepCLIException(1)


def _select(repo_root: Path, index: DeepIndex, arguments: List[str], *,
            update: bool, force: bool) -> Tuple[Set[str], Set[str]]:
    """Files to stage and tracked files to remove, for the given arguments."""
    ignore = IgnoreEngine(repo_root)
    tracked = set(index.entries)
    to_add: Set[str] = set()
    to_remove: Set[str] = set()
    ignored: List[str] = []

    for argument in arguments:
        rel = _relative(repo_root, argument)
        st = lstat(repo_root / rel if rel else repo_root)
        below = {p for p in tracked if not rel or p == rel or p.startswith(rel + "/")}
        if st is None and not below:
            if update:
                continue
            raise _fail(f"{argument} does not exist")
        for path in below:
            if index.entries[path].skip_worktree:
                continue
            (to_add if lstat(repo_root / path) is not None else to_remove).add(path)
        if st is None or update:
            continue
        if os.path.isdir(repo_root / rel) and not (repo_root / rel).is_symlink():
            nested: List[str] = []
            to_add.update(list_working_files(repo_root, None if force else ignore, tracked, rel, nested))
            for path in nested:
                if path not in tracked:
                    print(f"Deep: warning: {path} is a repository of its own and was not added", file=sys.stderr)
        elif rel in tracked or force or not ignore.is_ignored(rel):
            to_add.add(rel)
        else:
            ignored.append(rel)

    if ignored:
        raise _fail("these paths are ignored by .deepignore or .gitignore "
                    "(use -f to add them anyway):\n" + "\n".join(f"  {p}" for p in ignored))
    return to_add, to_remove


def run(args) -> None:
    """Execute the ``add`` command."""
    try:
        repo_root = find_repo()
    except FileNotFoundError as exc:
        raise _fail(str(exc))

    dg_dir = repo_root / DEEP_DIR
    update = getattr(args, "update", False)
    files = list(args.files)
    if not files:
        if update or getattr(args, "all", False):
            files = [str(repo_root)]
        else:
            print("Nothing specified, nothing added.\nMaybe you wanted to say 'deep add .'?", file=sys.stderr)
            raise DeepCLIException(1)

    from deep.storage.transaction import TransactionManager
    with TransactionManager(dg_dir) as tm:
        index = read_index(dg_dir)
        to_add, to_remove = _select(repo_root, index, files, update=update,
                                    force=getattr(args, "force", False))
        staged = stage_files(repo_root, index, sorted(to_add))

        tm.begin("add", details=" ".join(files))
        if to_remove:
            remove_multiple_from_index(dg_dir, sorted(to_remove))
        if staged:
            add_multiple_to_index(dg_dir, staged)
        tm.commit()

    for path in sorted(to_remove):
        print(f"Deep: staged deletion: {path}")
    if staged:
        print(f"Deep: added {len(staged)} files to the index.")
