"""
deep.commands.sync_cmd
~~~~~~~~~~~~~~~~~~~~~~
``deep sync``: pull the current branch from the remote it tracks.
"""

from __future__ import annotations

import sys
from argparse import Namespace

from deep.commands import pull_cmd
from deep.core.config import Config
from deep.core.constants import DEEP_DIR
from deep.core.errors import DeepCLIException
from deep.core.refs import get_current_branch
from deep.core.repository import find_repo


def run(args) -> None:
    """Execute the ``sync`` command."""
    try:
        repo_root = find_repo()
    except FileNotFoundError as exc:
        print(f"Deep: error: {exc}", file=sys.stderr)
        raise DeepCLIException(1)
    branch = get_current_branch(repo_root / DEEP_DIR)
    if not branch:
        print("Deep: error: cannot sync in detached HEAD state", file=sys.stderr)
        raise DeepCLIException(1)
    peer = getattr(args, "peer", None)
    remote = peer or Config(repo_root).get(f"branch.{branch}.remote") or "origin"
    print(f"Deep: syncing branch '{branch}' with '{remote}'...")
    pull_cmd.run(Namespace(url=peer, branch=None, rebase=getattr(args, "rebase", False)))
    print("Deep: sync complete.")
