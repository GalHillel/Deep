"""
deep.commands.push_cmd
~~~~~~~~~~~~~~~~~~~~~~
``deep push`` command implementation.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Dict, List

from deep.core.audit import AuditLog
from deep.core.config import Config
from deep.core.constants import DEEP_DIR
from deep.core.errors import DeepCLIException, DeepError
from deep.core.hooks import run_hook
from deep.core.identity import author_identity
from deep.core.refs import (get_branch, get_current_branch, get_tag, is_ancestor, list_tags,
                            resolve_commit, update_remote_ref, validate_ref_name)
from deep.core.repository import find_repo
from deep.core.telemetry import TelemetryCollector, Timer
from deep.network.auth import sanitize_url_for_logging
from deep.network.client import get_remote_client
from deep.network.remote import resolve_remote, set_upstream, upstream_branch
from deep.storage import odb
from deep.utils.ux import print_success


def _fail(message: str) -> DeepCLIException:
    print(f"Deep: error: {message}", file=sys.stderr)
    return DeepCLIException(1)


def _updates(dg_dir: Path, config: Config, args, branch: str | None) -> Dict[str, str]:
    """What to push: object IDs by the full name of the remote reference."""
    updates: Dict[str, str] = {}
    if branch:
        local, _, remote = branch.partition(":")
        remote = remote[len("refs/heads/"):] if remote.startswith("refs/heads/") else remote
        tag = None if remote or get_branch(dg_dir, local) else get_tag(dg_dir, local)
        sha = tag or get_branch(dg_dir, local) or (resolve_commit(dg_dir, local) if remote and local else None)
        if sha and not tag:
            validate_ref_name(remote or local)
            updates[f"refs/heads/{remote or (local if args.branch else upstream_branch(config, local))}"] = sha
        elif sha:
            updates[f"refs/tags/{local}"] = sha
        elif not getattr(args, "tags", False) or args.branch:
            raise _fail(f"Branch '{local}' not found locally")
    if getattr(args, "tags", False):
        updates.update({f"refs/tags/{name}": str(get_tag(dg_dir, name)) for name in list_tags(dg_dir)})
    if not updates:
        raise _fail("nothing to push (no branch determined and no tags found).")
    return updates


def _check_fast_forward(objects_dir: Path, client, ref: str, old: str, new: str) -> None:
    """Refuse to drop commits that the remote has and we do not."""
    if ref.startswith("refs/tags/"):
        raise _fail(f"the remote already has a different tag '{ref[10:]}'. Use --force to replace it.")
    if not odb.has_object(objects_dir, old):
        raise _fail(f"Updates were rejected for '{ref}': the remote contains work that you do not have "
                    "locally.\nDeep: hint: run 'deep pull' first.")
    if not is_ancestor(objects_dir, old, new):
        raise _fail(f"Updates were rejected for '{ref}': your branch is behind or has diverged from the remote."
                    "\nDeep: hint: run 'deep pull' first, or --force to discard the commits on the remote.")


def run(args) -> None:
    """Execute the ``push`` command."""
    try:
        repo_root = find_repo()
    except FileNotFoundError as exc:
        raise _fail(str(exc))
    dg_dir = repo_root / DEEP_DIR
    objects_dir = dg_dir / "objects"
    config = Config(repo_root)

    current = get_current_branch(dg_dir)
    name, url = resolve_remote(config, args.url, current)
    shown = sanitize_url_for_logging(url)
    branch = args.branch or current
    updates = _updates(dg_dir, config, args, branch)
    run_hook(dg_dir, "pre-push", args=[url, branch or ""])

    pushed: List[str] = []
    client = get_remote_client(url)
    try:
        with Timer(TelemetryCollector(dg_dir), "push"):
            remote_refs = client.ls_remote()
            # All checks first, so that a rejected branch stops the whole push.
            for ref, sha in updates.items():
                old = remote_refs.get(ref, odb.NULL_SHA)
                if old not in (sha, odb.NULL_SHA) and not getattr(args, "force", False):
                    _check_fast_forward(objects_dir, client, ref, old, sha)
            for ref, sha in updates.items():
                old = remote_refs.get(ref, odb.NULL_SHA)
                if old != sha:
                    print(f"Pushing {ref} to {shown}...")
                    client.push(objects_dir, ref, old, sha)
                    pushed.append(ref)
                if name and ref.startswith("refs/heads/"):
                    update_remote_ref(dg_dir, name, ref[len("refs/heads/"):], sha)
    except (DeepError, OSError) as exc:
        raise _fail(f"push failed: {exc}")
    finally:
        client.disconnect()

    if getattr(args, "set_upstream", False) and branch:
        local, _, remote_branch = branch.partition(":")
        if name is None:
            raise _fail("--set-upstream needs the name of a remote, not a URL")
        set_upstream(config, local, name, remote_branch or local)
        print(f"Branch '{local}' set up to track remote branch '{remote_branch or local}' from '{name}'.")
    if not pushed:
        print("Everything up-to-date.")
    for ref in pushed:
        AuditLog(dg_dir).record(author_identity(repo_root)[0], "push", ref=ref, sha=updates[ref], client=shown)
    print_success("push successful")
