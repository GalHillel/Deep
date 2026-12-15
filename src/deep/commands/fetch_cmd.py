"""
deep.commands.fetch_cmd
~~~~~~~~~~~~~~~~~~~~~~~
``deep fetch`` command implementation.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Optional

from deep.core.config import Config
from deep.core.constants import DEEP_DIR
from deep.core.errors import DeepCLIException, DeepError
from deep.core.refs import get_current_branch, is_valid_sha
from deep.core.repository import find_repo
from deep.network.auth import sanitize_url_for_logging
from deep.network.client import get_remote_client
from deep.network.remote import describe_updates, fetch_remote, list_remotes, resolve_remote
from deep.storage import odb


def run(args) -> None:
    """Execute the ``fetch`` command."""
    try:
        repo_root = find_repo()
    except FileNotFoundError as exc:
        print(f"Deep: error: {exc}", file=sys.stderr)
        raise DeepCLIException(1)
    dg_dir = repo_root / DEEP_DIR
    config = Config(repo_root)
    prune = getattr(args, "prune", False)

    if not getattr(args, "all", False):
        remote = args.url or resolve_remote(config, None, get_current_branch(dg_dir))[0]
        _fetch(dg_dir, config, remote, args.sha, prune)
        return
    remotes = sorted(list_remotes(config))
    if not remotes:
        print("No remotes configured.")
    failed = False
    for name in remotes:
        try:
            _fetch(dg_dir, config, name, args.sha, prune)
        except (DeepError, OSError) as exc:
            print(f"Deep: error: fetch from '{name}' failed: {exc}", file=sys.stderr)
            failed = True
    if failed:
        raise DeepCLIException(1)


def _fetch(dg_dir: Path, config: Config, name_or_url: str, what: Optional[str], prune: bool) -> None:
    """Fetch from one remote: everything, one branch, or one object ID."""
    name, url = resolve_remote(config, name_or_url)
    shown = sanitize_url_for_logging(url)
    print(f"Deep: fetching from {name} ({shown})..." if name else f"Deep: fetching from {shown}...")
    client = get_remote_client(url)
    try:
        if what and is_valid_sha(what):
            if odb.has_object(dg_dir / "objects", what):
                print(f"Object {what[:7]} already exists.")
            else:
                print(f"Deep: fetched {client.fetch(dg_dir / 'objects', [what])} objects.")
            return
        result = fetch_remote(dg_dir, client, name, branch=what, prune=prune)
    finally:
        client.disconnect()
    if not result.refs:
        print(f"Already up to date (empty remote '{name or shown}').")
    elif not result.objects and not result.updated:
        print(f"Remote '{name or shown}' up to date.")
    else:
        print(f"Deep: fetched {result.objects} objects.")
        describe_updates(result)
