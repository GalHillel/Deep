"""
deep.commands.rebase_cmd
~~~~~~~~~~~~~~~~~~~~~~~~
``deep rebase <branch>`` command implementation.
"""

from __future__ import annotations

import sys

from deep.core.constants import DEEP_DIR
from deep.core.errors import DeepCLIException, DeepError
from deep.core.merge import find_lca
from deep.core.rebase import RebaseConflictError, replay
from deep.core.refs import get_current_branch, resolve_commit, resolve_head
from deep.core.repository import find_repo, read_pseudo_ref, switch_to_commit
from deep.storage.index import read_index_no_lock
from deep.storage.transaction import TransactionManager


def _fail(message: str) -> DeepCLIException:
    print(f"Deep: error: {message}", file=sys.stderr)
    return DeepCLIException(1)


def run(args) -> None:
    """Execute the ``rebase`` command."""
    try:
        repo_root = find_repo()
    except FileNotFoundError as exc:
        raise _fail(str(exc))

    dg_dir = repo_root / DEEP_DIR
    if getattr(args, "interactive", False):
        raise _fail("interactive rebase is not supported.")
    # A rebase either completes or changes nothing, so there is never one to
    # continue or abort. Crashes are handled by the write-ahead log.
    if getattr(args, "continue_rebase", False):
        print("No rebase in progress to continue (current rebase model is atomic).")
        return
    if getattr(args, "abort", False):
        print("No active rebase to abort.")
        return

    revision = args.branch
    if revision is None:
        raise _fail("the following arguments are required: branch (when not using --continue/--abort)")
    if resolve_head(dg_dir) is None:
        raise _fail("no commits on current branch.")

    with TransactionManager(dg_dir) as tx:
        head = str(resolve_head(dg_dir))
        try:
            onto = resolve_commit(dg_dir, revision)
        except DeepError:
            raise _fail(f"revision '{revision}' not found.")

        base = find_lca(dg_dir / "objects", head, onto)
        if base == onto:
            print("Current branch is up to date.")
            return
        from deep.core.status import compute_status
        if (read_pseudo_ref(dg_dir, "MERGE_HEAD")
                or compute_status(repo_root, index=read_index_no_lock(dg_dir)).is_dirty):
            raise _fail("working directory not clean.")

        if base == head:
            new_head = onto
        else:
            try:
                new_head = replay(repo_root, dg_dir, head, onto)
            except RebaseConflictError as e:
                print(f"Rebase aborted: {e}\n"
                      f"Nothing was changed. 'deep merge {revision}' lets you resolve the conflict.",
                      file=sys.stderr)
                raise DeepCLIException(1)
        branch = get_current_branch(dg_dir)
        switch_to_commit(repo_root, tx, "rebase", new_head, details=f"rebase onto {revision}",
                         crash_point="REBASE_BEFORE_REF_UPDATE")

    if base == head:
        print(f"Fast-forwarded to {revision}.")
    else:
        print(f"Deep: Successfully rebased and updated {branch or 'HEAD'}.")
