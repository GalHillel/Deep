"""
deep.commands.stash_cmd
~~~~~~~~~~~~~~~~~~~~~~~
``deep stash [save|push|pop|apply|list|drop|clear]`` command implementation.
"""

from __future__ import annotations

import sys

from deep.core.constants import DEEP_DIR
from deep.core.errors import DeepCLIException
from deep.core.repository import find_repo
from deep.core.stash import (apply_stash, clear_stash, drop_stash, get_stash_list, parse_stash_index,
                             pop_stash, save_stash)


def run(args) -> None:
    """Execute the ``stash`` command."""
    try:
        repo_root = find_repo()
    except FileNotFoundError as exc:
        print(f"Deep: error: {exc}", file=sys.stderr)
        raise DeepCLIException(1)

    action = getattr(args, "action", None) or "save"
    argument = getattr(args, "message", None)
    option = getattr(args, "message_option", None)
    if option is not None:
        if action not in ("save", "push") or argument is not None:
            print("Deep: error: -m gives the message for 'deep stash push'.", file=sys.stderr)
            raise DeepCLIException(1)
        argument = option

    if action in ("save", "push"):
        sha = save_stash(repo_root, message=argument)
        if sha:
            print(f"Saved working directory and index state WIP: {sha[:7]}")
        else:
            print("No local changes to save")
    elif action == "list":
        from deep.storage.objects import read_object
        dg_dir = repo_root / DEEP_DIR
        for i, sha in enumerate(reversed(get_stash_list(dg_dir))):
            try:
                message = read_object(dg_dir / "objects", sha).message
            except (FileNotFoundError, ValueError):
                message = f"[broken object {sha[:7]}]"
            print(f"stash@{{{i}}}: {message}")
    elif action in ("pop", "apply"):
        command = pop_stash if action == "pop" else apply_stash
        if not command(repo_root, parse_stash_index(argument)):
            raise DeepCLIException(1)
    elif action == "drop":
        drop_stash(repo_root, parse_stash_index(argument))
    elif action == "clear":
        clear_stash(repo_root)
    else:
        print(f"Unknown stash action: {action}", file=sys.stderr)
        raise DeepCLIException(1)
