"""
deep.commands.mirror_cmd
~~~~~~~~~~~~~~~~~~~~~~~~
``deep mirror <source> <path>``: a repository with all branches and tags of another.
"""

from __future__ import annotations

import sys
from pathlib import Path

from deep.commands.clone_cmd import clone
from deep.core.constants import DEEP_DIR
from deep.core.errors import DeepCLIException, DeepError
from deep.core.refs import get_branch, list_remote_branches, get_remote_ref, update_branch
from deep.network.remote import config_for
from deep.network.transport import is_local_path, local_path


def run(args) -> None:
    """Execute the ``mirror`` command."""
    url, path = args.url, Path(args.path).resolve()
    if path.exists() and (not path.is_dir() or any(path.iterdir())):
        print(f"Deep: error: destination path '{path}' already exists and is not empty.", file=sys.stderr)
        raise DeepCLIException(1)
    if is_local_path(url):
        url = str(Path(local_path(url)).resolve())
    print(f"Mirroring {url} into {path}...")
    try:
        clone(url, path)
    except (DeepError, OSError, ValueError) as exc:
        print(f"Deep: error: mirror failed: {exc}", file=sys.stderr)
        raise DeepCLIException(1)
    dg_dir = path / DEEP_DIR
    branches = list_remote_branches(dg_dir).get("origin", [])
    for name in branches:
        if get_branch(dg_dir, name) is None:
            update_branch(dg_dir, name, str(get_remote_ref(dg_dir, "origin", name)))
    config = config_for(dg_dir)
    config.set_local("remote.origin.fetch", "+refs/*:refs/*")
    config.set_local("core.mirror", "true")
    print(f"Mirror complete: {len(branches)} branches.")
