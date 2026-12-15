"""
deep.network.remote
~~~~~~~~~~~~~~~~~~~

Named remotes and fetching, shared by ``fetch``, ``pull``, ``clone``,
``sync`` and ``mirror``.

Locks are held only while references are written, never during a transfer, so
a slow connection does not block other commands.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from deep.core.config import Config
from deep.core.constants import DEEP_DIR
from deep.core.errors import DeepError
from deep.network.negotiation import check_complete
from deep.storage import odb


@dataclass
class FetchResult:
    """What a fetch found and changed."""
    refs: Dict[str, str]
    objects: int = 0
    updated: List[str] = field(default_factory=list)


def config_for(dg_dir: Path) -> Config:
    """Configuration of a repository given its metadata directory."""
    return Config(dg_dir.parent if dg_dir.name == DEEP_DIR else dg_dir)


def list_remotes(config: Config) -> Dict[str, str]:
    """URLs of the configured remotes by name."""
    return {section[len("remote."):]: config.parser.get(section, "url")
            for section in config.parser.sections()
            if section.startswith("remote.") and config.parser.has_option(section, "url")}


def resolve_remote(config: Config, name_or_url: Optional[str], branch: Optional[str] = None) -> Tuple[Optional[str], str]:
    """Return ``(name, url)``; the name is None for a plain URL.

    Without an argument this is the remote that ``branch`` tracks, or origin.
    """
    if name_or_url is None:
        name_or_url = (config.get(f"branch.{branch}.remote") if branch else None) or "origin"
        if name_or_url not in list_remotes(config):
            raise DeepError(f"No remote named '{name_or_url}'. Add one with 'deep remote add {name_or_url} <url>'.")
    url = list_remotes(config).get(name_or_url)
    return (name_or_url, url) if url else (None, name_or_url)


def upstream_branch(config: Config, branch: str) -> str:
    """Name of the branch on the remote that ``branch`` tracks."""
    merge = config.get(f"branch.{branch}.merge") or ""
    return merge[len("refs/heads/"):] if merge.startswith("refs/heads/") else branch


def set_upstream(config: Config, branch: str, remote: str, remote_branch: str) -> None:
    config.set_local(f"branch.{branch}.remote", remote)
    config.set_local(f"branch.{branch}.merge", f"refs/heads/{remote_branch}")


def store_tags(dg_dir: Path, refs: Dict[str, str]) -> List[str]:
    """Create tags that do not exist here yet; existing ones never change."""
    from deep.core.refs import create_tag, get_tag
    created = []
    for ref, sha in refs.items():
        name = ref[len("refs/tags/"):]
        if ref.startswith("refs/tags/") and get_tag(dg_dir, name) is None \
                and odb.has_object(dg_dir / "objects", sha):
            create_tag(dg_dir, name, sha)
            created.append(ref)
    return created


def store_tracking_refs(dg_dir: Path, remote: str, refs: Dict[str, str], prune: bool = False) -> List[str]:
    """Record where the branches of a remote are; return those that moved."""
    from deep.core.refs import delete_remote_ref, get_remote_ref, list_remote_branches, update_remote_ref
    changed = []
    branches = {ref[len("refs/heads/"):]: sha for ref, sha in refs.items() if ref.startswith("refs/heads/")}
    if prune:
        for name in list_remote_branches(dg_dir).get(remote, []):
            if name not in branches:
                delete_remote_ref(dg_dir, remote, name)
                changed.append(f"refs/heads/{name}")
    for name, sha in branches.items():
        if get_remote_ref(dg_dir, remote, name) != sha:
            update_remote_ref(dg_dir, remote, name, sha)
            changed.append(f"refs/heads/{name}")
    return changed


def fetch_remote(dg_dir: Path, client, remote: Optional[str] = None, branch: Optional[str] = None,
                 prune: bool = False) -> FetchResult:
    """Fetch branches and tags, or only ``branch``.

    Tracking references are updated when ``remote`` is a configured name.

    Raises:
        DeepError: the branch does not exist there, or objects are missing
            after the transfer. References are only written if all is well.
    """
    from deep.core.refs import all_ref_shas
    objects_dir = dg_dir / "objects"
    known = list(all_ref_shas(dg_dir).values())
    refs = client.ls_remote()
    if branch is None:
        wanted = {ref: sha for ref, sha in refs.items() if ref.startswith(("refs/heads/", "refs/tags/"))}
    else:
        ref = f"refs/heads/{branch}"
        if ref not in refs:
            raise DeepError(f"Remote branch '{branch}' not found")
        wanted = {ref: refs[ref]}
    missing = sorted({sha for sha in wanted.values() if not odb.has_object(objects_dir, sha)})
    partial = config_for(dg_dir).get(f"remote.{remote}.partialclonefilter") if remote else None
    count = client.fetch(objects_dir, missing, filter_spec=partial) if missing else 0
    if missing and not partial:
        check_complete(objects_dir, missing, known)
    result = FetchResult(refs, count)
    if remote:
        result.updated += store_tracking_refs(dg_dir, remote, wanted, prune=prune and branch is None)
    result.updated += store_tags(dg_dir, refs)
    return result


def describe_updates(result: FetchResult) -> None:
    """Print the references that a fetch changed."""
    for ref in result.updated:
        kind, _, name = ref[len("refs/"):].partition("/")
        state = result.refs.get(ref, "deleted")[:7]
        print(f"  {'tag' if kind == 'tags' else 'branch'} {name} -> {state}")
