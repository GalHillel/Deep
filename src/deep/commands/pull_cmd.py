"""
deep.commands.pull_cmd
~~~~~~~~~~~~~~~~~~~~~~
``deep pull [<remote>] [<branch>]``: fetch, then merge or rebase.
"""

from __future__ import annotations

import sys
from argparse import Namespace

from deep.core.config import Config
from deep.core.constants import DEEP_DIR
from deep.core.errors import DeepCLIException, DeepError
from deep.core.refs import get_current_branch, is_ancestor, resolve_head
from deep.core.repository import find_repo, read_pseudo_ref, switch_to_commit
from deep.network.auth import sanitize_url_for_logging
from deep.network.client import get_remote_client
from deep.network.remote import fetch_remote, resolve_remote, upstream_branch
from deep.storage.transaction import TransactionManager


def _fail(message: str) -> DeepCLIException:
    print(f"Deep: error: {message}", file=sys.stderr)
    return DeepCLIException(1)


def run(args) -> None:
    """Execute the ``pull`` command."""
    try:
        repo_root = find_repo()
    except FileNotFoundError as exc:
        raise _fail(str(exc))
    dg_dir = repo_root / DEEP_DIR
    config = Config(repo_root)
    current = get_current_branch(dg_dir)
    name, url = resolve_remote(config, args.url, current)
    branch = args.branch or (upstream_branch(config, current) if current else None)
    if not branch:
        raise _fail("could not determine branch to pull. Specify a branch.")
    if read_pseudo_ref(dg_dir, "MERGE_HEAD"):
        raise _fail("a merge is in progress. Commit it or run 'deep merge --abort' first.")

    shown = sanitize_url_for_logging(url)
    print(f"Pulling '{branch}' from {shown}...")
    client = get_remote_client(url)
    try:
        result = fetch_remote(dg_dir, client, name, branch=branch)
    except (DeepError, OSError) as exc:
        raise _fail(f"pull failed: {exc}")
    finally:
        client.disconnect()
    if result.objects:
        print(f"Fetched {result.objects} objects.")
    theirs = result.refs[f"refs/heads/{branch}"]

    head = resolve_head(dg_dir)
    if head is None:
        # The first commits of an empty repository. Files in the way stop it.
        with TransactionManager(dg_dir) as tx:
            switch_to_commit(repo_root, tx, "pull", theirs, details=f"pull from {shown}", save_orig_head=False)
        print(f"Checked out {theirs[:7]}.")
    elif is_ancestor(dg_dir / "objects", theirs, head):
        print("Already up to date.")
    elif getattr(args, "rebase", False):
        from deep.commands.rebase_cmd import run as rebase
        rebase(Namespace(branch=theirs, interactive=False, continue_rebase=False, abort=False))
    else:
        from deep.commands.merge_cmd import run as merge
        merge(Namespace(branch=theirs, message=f"Merge branch '{branch}' of {shown}"))
