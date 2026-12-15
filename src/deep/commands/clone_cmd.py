"""
deep.commands.clone_cmd
~~~~~~~~~~~~~~~~~~~~~~~
``deep clone`` command implementation.

Works with Git servers (HTTPS and SSH), Deep daemons, and repositories of Deep
or Git on this machine.
"""

from __future__ import annotations

import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Optional

from deep.core.constants import DEEP_DIR
from deep.core.errors import DeepCLIException, DeepError
from deep.core.refs import update_branch, update_head
from deep.core.repository import init_repo, switch_to_commit
from deep.network.auth import sanitize_url_for_logging
from deep.network.client import get_remote_client
from deep.network.negotiation import check_complete
from deep.network.remote import config_for, set_upstream, store_tags, store_tracking_refs
from deep.network.transport import is_local_path, local_path
from deep.storage.transaction import TransactionManager


def directory_name(url: str) -> str:
    """Name for a new clone: the last part of the URL, without ``.git``."""
    name = re.split(r"[/\\:]", url.rstrip("/\\"))[-1]
    return re.sub(r"\.(git|deep)$", "", name)


def parse_date(value: str) -> int:
    """Seconds since 1970 for a timestamp or an ISO date."""
    try:
        return int(float(value))
    except ValueError:
        pass
    try:
        return int(datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp())
    except ValueError:
        raise DeepError(f"Cannot parse date '{value}'. Use for example 2024-01-31.") from None


def run(args) -> None:
    """Execute the ``clone`` command."""
    url = args.url
    target = Path(args.dir or directory_name(url)).resolve()
    existed = target.exists()
    if existed and (not target.is_dir() or any(target.iterdir())):
        print(f"Deep: error: Target directory '{target}' already exists and is not empty", file=sys.stderr)
        raise DeepCLIException(1)
    depth = getattr(args, "depth", None)
    if depth is not None and depth < 1:
        raise DeepError("--depth must be a positive number")
    since = getattr(args, "shallow_since", None)
    if is_local_path(url):
        # Must also work from inside the clone.
        url = str(Path(local_path(url)).resolve())

    print(f"Deep: cloning into '{target}'...")
    try:
        clone(url, target, mirror=getattr(args, "mirror", False), depth=depth,
              filter_spec=getattr(args, "filter", None), since=parse_date(since) if since else None,
              token=getattr(args, "token", None))
    except BaseException:
        from deep.utils.logger import shutdown_logging
        from deep.utils.system import safe_rmtree
        shutdown_logging()
        if target.exists():
            safe_rmtree(target, ignore_errors=True)
            if existed:
                target.mkdir(exist_ok=True)
        raise
    print("Done.")


def clone(url: str, target: Path, mirror: bool = False, depth: Optional[int] = None,
          filter_spec: Optional[str] = None, since: Optional[int] = None, token: Optional[str] = None) -> None:
    """Create ``target`` from the repository at ``url``."""
    client = get_remote_client(url, auth_token=token)
    init_repo(target, bare=mirror)
    dg_dir = target if mirror else target / DEEP_DIR
    objects_dir = dg_dir / "objects"
    refs, head_ref = client.clone(objects_dir, depth=depth, filter_spec=filter_spec, shallow_since=since)

    config = config_for(dg_dir)
    config.set_local("remote.origin.url", sanitized(url))
    if mirror:
        config.set_local("remote.origin.mirror", "true")
        config.set_local("remote.origin.fetch", "+refs/*:refs/*")
    if filter_spec:
        config.set_local("remote.origin.promisor", "true")
        config.set_local("remote.origin.partialclonefilter", filter_spec)
    else:
        check_complete(objects_dir, refs.to_clone(), [])

    heads = {ref[len("refs/heads/"):]: sha for ref, sha in refs.items() if ref.startswith("refs/heads/")}
    branch = head_ref[len("refs/heads/"):] if head_ref and head_ref.startswith("refs/heads/") else "main"
    if mirror:
        for name, sha in heads.items():
            update_branch(dg_dir, name, sha)
    else:
        store_tracking_refs(dg_dir, "origin", refs)
        set_upstream(config, branch, "origin", branch)
    store_tags(dg_dir, refs)
    update_head(dg_dir, f"ref: refs/heads/{branch}")

    if branch not in heads:
        print("Deep: warning: Remote repository appears empty" if not heads else
              f"Deep: warning: the remote's HEAD points to '{branch}', which does not exist; "
              "nothing was checked out", file=sys.stderr)
    elif not mirror:
        with TransactionManager(dg_dir) as tx:
            switch_to_commit(target, tx, "clone", heads[branch], details=f"clone from {sanitize_url_for_logging(url)}",
                             force=True, save_orig_head=False)


def sanitized(url: str) -> str:
    """The URL to remember: credentials do not belong into the configuration."""
    m = re.match(r"^(https?://)([^/@:]*)(:[^/@]*)?@(.*)$", url)
    if not m or not m.group(3):
        return url
    print("Deep: warning: the password in the URL is not saved. Set DEEP_TOKEN (and DEEP_TOKEN_HOST) instead.",
          file=sys.stderr)
    return m.group(1) + m.group(4)
