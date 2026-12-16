"""
deep.commands.tag_cmd
~~~~~~~~~~~~~~~~~~~~~
``deep tag``: list, create and delete tags.
"""

from __future__ import annotations

import sys

from deep.core.constants import DEEP_DIR
from deep.core.errors import DeepCLIException
from deep.core.identity import author_string, commit_time
from deep.core.refs import create_tag, delete_tag, get_tag, list_tags, resolve_revision
from deep.core.repository import find_repo
from deep.storage.objects import Tag, read_object


def run(args) -> None:
    """Execute the ``tag`` command."""
    try:
        repo_root = find_repo()
    except FileNotFoundError as exc:
        print(f"Deep: error: {exc}", file=sys.stderr)
        raise DeepCLIException(1)
    dg_dir = repo_root / DEEP_DIR
    objects_dir = dg_dir / "objects"
    name = args.name

    if getattr(args, "delete", False):
        if not name:
            print("Deep: error: tag name required for deletion", file=sys.stderr)
            raise DeepCLIException(1)
        try:
            delete_tag(dg_dir, name)
        except (FileNotFoundError, ValueError) as e:
            print(f"Deep: error: {e}", file=sys.stderr)
            raise DeepCLIException(1)
        print(f"Deleted tag '{name}'")
        return

    if not name:
        for tag in list_tags(dg_dir):
            print(tag)
        return

    target = getattr(args, "target", None) or "HEAD"
    sha = resolve_revision(dg_dir, target)
    if not sha:
        reason = "no commits to tag" if target == "HEAD" else f"'{target}' is not a known revision"
        print(f"Deep: error: {reason}", file=sys.stderr)
        raise DeepCLIException(1)

    try:
        if get_tag(dg_dir, name):
            raise FileExistsError(f"Tag '{name}' already exists")
        if getattr(args, "annotate", False) or args.message is not None:
            timestamp, timezone = commit_time()
            sha = Tag(target_sha=sha, target_type=read_object(objects_dir, sha).OBJ_TYPE, tag_name=name,
                      tagger=author_string(repo_root, warn=True), message=(args.message or f"Annotated tag {name}").strip("\n") + "\n",
                      timestamp=timestamp, timezone=timezone).write(objects_dir)
        create_tag(dg_dir, name, sha)
    except (FileExistsError, ValueError) as e:
        print(f"Deep: error: {e}", file=sys.stderr)
        raise DeepCLIException(1)
