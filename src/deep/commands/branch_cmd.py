"""
deep.commands.branch_cmd
~~~~~~~~~~~~~~~~~~~~~~~~
``deep branch``: list, create and delete branches.
"""

from __future__ import annotations

import sys
from pathlib import Path

from deep.core.config import Config
from deep.core.constants import DEEP_DIR
from deep.core.errors import DeepCLIException, DeepError
from deep.core.refs import (
    delete_branch,
    get_branch,
    get_current_branch,
    get_remote_ref,
    is_ancestor,
    list_branches,
    list_remote_branches,
    resolve_head,
    resolve_revision,
    update_branch,
)
from deep.core.repository import find_repo
from deep.storage.objects import Commit, read_object
from deep.storage.transaction import TransactionManager
from deep.utils.ux import Color


def run(args) -> None:
    """Execute the ``branch`` command."""
    try:
        repo_root = find_repo()
    except FileNotFoundError as exc:
        print(f"Deep: error: {exc}", file=sys.stderr)
        raise DeepCLIException(1)
    dg_dir = repo_root / DEEP_DIR
    force_delete = getattr(args, "force_delete", False)

    if getattr(args, "delete", False) or force_delete:
        if not args.name:
            print("Deep: error: branch name required for deletion", file=sys.stderr)
            raise DeepCLIException(1)
        _delete(dg_dir, args.name, force_delete)
    elif args.name is None:
        verbosity = 2 if getattr(args, "vv", False) else getattr(args, "verbose", 0)
        _list(repo_root, dg_dir, getattr(args, "all", False), verbosity)
    else:
        _create(dg_dir, args.name, getattr(args, "start_point", None) or "HEAD", getattr(args, "force", False))


def _is_merged(repo_root: Path, name: str, sha: str) -> bool:
    """Whether the commits of a branch are also in HEAD or on its remote."""
    dg_dir = repo_root / DEEP_DIR
    remote = Config(repo_root).get(f"branch.{name}.remote")
    tips = [resolve_head(dg_dir), get_remote_ref(dg_dir, remote, name) if remote else None]
    return any(tip and is_ancestor(dg_dir / "objects", sha, tip) for tip in tips)


def _delete(dg_dir: Path, name: str, force: bool) -> None:
    sha = get_branch(dg_dir, name)
    if sha and not force and name != get_current_branch(dg_dir) and not _is_merged(dg_dir.parent, name, sha):
        raise DeepError(f"branch '{name}' is not fully merged. Use 'deep branch -D {name}' to delete it anyway.")
    with TransactionManager(dg_dir) as tx:
        tx.begin("branch_delete")
        try:
            delete_branch(dg_dir, name)
        except FileNotFoundError as e:
            raise DeepError(str(e)) from e
        tx.commit()
    print(f"Deleted branch '{name}'" + (f" (was {sha[:7]})." if sha else "."))


def _create(dg_dir: Path, name: str, start_point: str, force: bool) -> None:
    sha = resolve_revision(dg_dir, start_point + "^{commit}")
    if sha is None:
        raise DeepError(f"Not a valid object name: '{start_point}'")
    if get_branch(dg_dir, name):
        if not force:
            raise DeepError(f"a branch named '{name}' already exists. Use --force to move it.")
        if name == get_current_branch(dg_dir):
            raise DeepError(f"cannot move '{name}': it is checked out")
    with TransactionManager(dg_dir) as tx:
        tx.begin("branch_create")
        update_branch(dg_dir, name, sha)
        tx.commit()
    print(f"Created branch '{name}' at {sha[:7]}")


def _list(repo_root: Path, dg_dir: Path, include_remotes: bool, verbosity: int) -> None:
    current = get_current_branch(dg_dir)
    rows = [(name, get_branch(dg_dir, name), False) for name in list_branches(dg_dir)]
    if include_remotes:
        rows += [(f"remotes/{remote}/{name}", get_remote_ref(dg_dir, remote, name), True)
                 for remote, names in list_remote_branches(dg_dir).items() for name in names]
    if not rows:
        print("No branches yet (make a commit first).")
        return
    if current is None:
        head = resolve_head(dg_dir)
        print(Color.wrap(Color.GREEN, f"* (HEAD detached at {head[:7] if head else '?'})"))

    config = Config(repo_root)
    for name, sha, is_remote in rows:
        line = ("* " if name == current and not is_remote else "  ") + name
        if verbosity:
            line += f" {Color.wrap(Color.YELLOW, sha[:7] if sha else 'unknown')}"
        if verbosity > 1 and not is_remote:
            remote, merge = config.get(f"branch.{name}.remote"), config.get(f"branch.{name}.merge")
            if remote and merge:
                tracking = f"{remote}/{merge.replace('refs/heads/', '')}"
                line += f" [{Color.wrap(Color.BLUE, tracking)}]"
        if verbosity and sha:
            commit = read_object(dg_dir / "objects", sha)
            if isinstance(commit, Commit):
                line += " " + (commit.message.splitlines() or [""])[0]
        if name == current and not is_remote:
            line = Color.wrap(Color.GREEN, line)
        elif is_remote:
            line = Color.wrap(Color.RED, line)
        print(line)
