"""
deep.commands.ls_tree_cmd
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
Deep ``ls-tree`` command implementation.
Lists the contents of a tree object.
"""

from __future__ import annotations
from deep.core.errors import DeepCLIException

import sys
from pathlib import Path

from deep.storage.objects import Commit, Tag, Tree, read_object
from deep.core.refs import resolve_revision
from deep.core.constants import DEEP_DIR
from deep.core.repository import find_repo


def run(args) -> None:  # type: ignore[no-untyped-def]
    """Execute the ``ls-tree`` command."""
    try:
        repo_root = find_repo()
    except FileNotFoundError as exc:
        print(f"Deep: error: {exc}", file=sys.stderr)
        raise DeepCLIException(1)

    dg_dir = repo_root / DEEP_DIR
    objects_dir = dg_dir / "objects"
    
    treeish = args.treeish
    sha = resolve_revision(dg_dir, treeish)
    
    if not sha:
        print(f"Deep: error: revision '{treeish}' not found", file=sys.stderr)
        raise DeepCLIException(1)
        
    obj = read_object(objects_dir, sha)
    while isinstance(obj, Tag):
        obj = read_object(objects_dir, obj.target_sha)

    # If it's a commit, get its tree
    if isinstance(obj, Commit):
        sha = obj.tree_sha
        obj = read_object(objects_dir, sha)
        
    if not isinstance(obj, Tree):
        print(f"Deep: error: object '{treeish}' is not a tree or commit", file=sys.stderr)
        raise DeepCLIException(1)
        
    recursive = getattr(args, "recursive", False)
    _list_tree(objects_dir, obj, "", recursive)


def _list_tree(objects_dir: Path, tree: Tree, prefix: str, recursive: bool) -> None:
    """Print entries as Git does: ``<mode> <type> <id>\\t<path>``."""
    for entry in tree.entries:
        path = prefix + entry.name
        if entry.is_tree and recursive:
            _list_tree(objects_dir, read_object(objects_dir, entry.sha), path + "/", recursive)
            continue
        kind = "tree" if entry.is_tree else "commit" if entry.is_gitlink else "blob"
        print(f"{entry.mode:0>6} {kind} {entry.sha}\t{path}")
