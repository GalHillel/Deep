"""
deep.commands.checkout_cmd
~~~~~~~~~~~~~~~~~~~~~~~~~~
Deep ``checkout`` command: switch branches or restore files.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import List, Optional

from deep.core.constants import DEEP_DIR
from deep.core.errors import DeepCLIException, DeepError
from deep.core.refs import resolve_commit, resolve_revision
from deep.core.repository import checkout, find_repo
from deep.core.worktree import FileMap, commit_files, index_files, write_file
from deep.storage.index import make_entry, read_index_no_lock, write_index_no_lock
from deep.storage.transaction import TransactionManager


def _fail(message: str, code: int = 1) -> DeepCLIException:
    print(f"Deep: error: {message}", file=sys.stderr)
    return DeepCLIException(code)


def _has_separator() -> bool:
    """Whether ``--`` was typed (argparse swallows it)."""
    try:
        return "--" in sys.argv[sys.argv.index("checkout"):]
    except ValueError:
        return False


def _restore(repo_root: Path, tx: TransactionManager, revision: Optional[str], paths: List[str]) -> None:
    """Overwrite files with their version from a commit or from the index."""
    from deep.storage.objects import read_object

    dg_dir = repo_root / DEEP_DIR
    objects_dir = dg_dir / "objects"
    index = read_index_no_lock(dg_dir)
    if revision is None:
        conflicts = set(index.conflicts())
        source: FileMap = {p: v for p, v in index_files(index).items() if p not in conflicts}
        source_name = "index"
    else:
        sha = resolve_commit(dg_dir, revision)
        source, source_name = commit_files(objects_dir, sha), sha[:7]

    selected: List[str] = []
    for argument in paths:
        try:
            rel = Path(os.path.abspath(argument)).relative_to(repo_root).as_posix()
        except ValueError:
            raise _fail(f"path '{argument}' is outside repository.")
        matches = [p for p in source if rel == "." or p == rel or p.startswith(rel + "/")]
        if not matches:
            raise _fail(f"path '{rel}' not found in {source_name}.")
        selected += matches

    tx.begin("checkout_paths", details=" ".join(paths))
    for path in dict.fromkeys(selected):
        mode, blob = source[path]
        st = write_file(repo_root, path, mode, read_object(objects_dir, blob).data)
        index.entries[path] = make_entry(path, blob, mode, st)
    write_index_no_lock(dg_dir, index)
    tx.commit()
    for _ in selected:
        print(f"Updated 1 path from {source_name}")


def run(args: argparse.Namespace) -> None:
    """Execute the ``checkout`` command."""
    try:
        repo_root = find_repo()
    except FileNotFoundError as exc:
        raise _fail(str(exc))

    dg_dir = repo_root / DEEP_DIR
    paths = list(getattr(args, "paths", None) or [])
    target = args.target
    if not target:
        raise _fail("branch name or commit SHA required.", 2)

    with TransactionManager(dg_dir) as tx:
        if getattr(args, "branch", False):
            start = paths[0] if paths else None
            print("Deep: " + checkout(repo_root, target, create_branch=True, tx=tx, start_point=start,
                                      force=getattr(args, "force", False)))
            return

        known = target != "--" and resolve_revision(dg_dir, target) is not None
        separator = _has_separator()
        if not paths and not separator and not known:
            # A lone argument that is no revision can still be a file.
            rel = Path(os.path.abspath(target))
            try:
                tracked = rel.relative_to(repo_root).as_posix() in read_index_no_lock(dg_dir).entries
            except ValueError:
                tracked = False
            if tracked:
                paths, target = [target], "--"
        if separator and not known and target != "--":
            paths.insert(0, target)
            target = "--"
        if separator and known and not paths:
            # "checkout -- name": the name is a path even if a branch exists.
            if sys.argv[-1] == target and sys.argv[-2] == "--":
                paths, target = [target], "--"
        if paths:
            if target != "--" and not known:
                raise _fail(f"'{target}' is not a branch or a valid commit SHA")
            _restore(repo_root, tx, None if target == "--" else target, paths)
            return
        if target == "--":
            raise _fail("nothing specified. Please provide paths or a branch name.", 2)
        try:
            print("Deep: " + checkout(repo_root, target, force=getattr(args, "force", False), tx=tx))
        except (DeepError, ValueError) as exc:
            raise _fail(str(exc))
