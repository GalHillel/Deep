"""
deep.commands.show_cmd
~~~~~~~~~~~~~~~~~~~~~~
``deep show``: an object with, for commits, the changes it made.
"""

from __future__ import annotations

import sys
from pathlib import Path

from deep.core.constants import DEEP_DIR
from deep.core.diff import print_changes, tree_changes
from deep.core.errors import DeepCLIException
from deep.core.refs import resolve_revision
from deep.core.repository import find_repo
from deep.storage.objects import Blob, Commit, Tag, Tree, read_object, read_shallow
from deep.utils.utils import format_date
from deep.utils.ux import Color


def run(args) -> None:
    """Execute the ``show`` command."""
    try:
        repo_root = find_repo()
    except FileNotFoundError as exc:
        print(f"Deep: error: {exc}", file=sys.stderr)
        raise DeepCLIException(1)

    dg_dir = repo_root / DEEP_DIR
    name = getattr(args, "object", "HEAD")
    sha = resolve_revision(dg_dir, name)
    if not sha:
        print(f"Deep: error: object '{name}' not found", file=sys.stderr)
        raise DeepCLIException(1)
    show_object(dg_dir, sha)


def show_object(dg_dir: Path, sha: str) -> None:
    obj = read_object(dg_dir / "objects", sha)
    if isinstance(obj, Tag):
        print(Color.wrap(Color.YELLOW, f"tag {obj.tag_name}"))
        print(f"Tagger: {obj.tagger}")
        print(f"Date:   {format_date(obj.timestamp, obj.timezone)}")
        print(f"\n{obj.message.rstrip()}\n")
        show_object(dg_dir, obj.target_sha)
    elif isinstance(obj, Commit):
        print(Color.wrap(Color.YELLOW, f"commit {sha}"))
        if len(obj.parent_shas) > 1:
            print(f"Merge: {' '.join(p[:7] for p in obj.parent_shas)}")
        print(f"{Color.wrap(Color.BOLD, 'Author:')} {obj.author}")
        print(f"{Color.wrap(Color.BOLD, 'Date:')}   {format_date(obj.timestamp, obj.timezone)}\n")
        for line in obj.message.splitlines():
            print(f"    {line}")
        print()
        # The oldest commits of a shallow clone are shown like first commits.
        parent = obj.parent_shas[0] if obj.parent_shas and sha not in read_shallow(dg_dir) else None
        print_changes(tree_changes(dg_dir, parent, sha))
    elif isinstance(obj, Tree):
        print(Color.wrap(Color.YELLOW, f"tree {sha}") + "\n")
        for entry in obj.entries:
            print(entry.name + ("/" if entry.mode.lstrip("0") == "40000" else ""))
    elif isinstance(obj, Blob):
        sys.stdout.flush()
        out = getattr(sys.stdout, "buffer", None)
        if out is not None:
            out.write(obj.data)
            out.flush()
        else:
            sys.stdout.write(obj.data.decode("utf-8", "replace"))
    else:
        print(f"object {sha}\ntype: {obj.OBJ_TYPE}")
