"""
deep.commands.rollback_cmd
~~~~~~~~~~~~~~~~~~~~~~~~~~
``deep rollback [<commit>] [--verify]`` command implementation.

Undoes the last operation that moved the current branch, as recorded in the
write-ahead log, or goes back to a given commit. Uncommitted work is never
discarded: if it is in the way, the command stops.
"""

from __future__ import annotations

import sys
from typing import Optional

from deep.core.constants import DEEP_DIR
from deep.core.errors import DeepCLIException
from deep.core.refs import get_current_branch, resolve_commit, resolve_head
from deep.core.repository import (_get_tree_files, require_nothing_staged, find_repo,  # noqa: F401
                                  switch_to_commit)
from deep.storage.objects import read_object
from deep.storage.transaction import TransactionManager
from deep.storage.txlog import TransactionLog
from deep.utils.ux import Color


def _verify_log(log: TransactionLog) -> None:
    print("⚓️ Checking the signatures in the write-ahead log...")
    failures = [tx_id for tx_id, valid in log.verify_all() if not valid]
    if failures:
        print(f"⚠️  {len(failures)} log record(s) have an invalid signature:",
              file=sys.stderr)
        for tx_id in failures:
            print(f"   - {tx_id}", file=sys.stderr)
        print("Nothing was rolled back.", file=sys.stderr)
        raise DeepCLIException(1)
    print("✅ All signatures are valid.")
    print("")


def _previous_position(log: TransactionLog, branch: Optional[str], head: str) -> Optional[str]:
    """Where the current branch was before the operation that led to ``head``."""
    records = log.read_all()
    committed = {r.tx_id for r in records if r.status == "COMMIT"}
    names = (branch, f"refs/heads/{branch}") if branch else ("HEAD",)
    for record in reversed(records):
        if (record.status == "BEGIN" and record.tx_id in committed and record.branch_ref in names
                and record.target_object_id == head and not record.head_value
                and record.operation != "rollback"):
            if record.previous_commit_sha == head:
                continue  # it moved nothing, such as "reset --hard HEAD"
            if not record.previous_commit_sha:
                return None
            print(f"⚓️ Rolling back transaction '{record.tx_id}' ({record.operation}).")
            return record.previous_commit_sha
    parents = read_object(log.dg_dir / "objects", head).parent_shas
    if parents:
        print("⚓️ The log has no record of this commit. Going back to its parent.")
    return parents[0] if parents else None


def run(args) -> None:
    """Execute the ``rollback`` command."""
    try:
        repo_root = find_repo()
    except FileNotFoundError as exc:
        print(f"Deep: error: {exc}", file=sys.stderr)
        raise DeepCLIException(1)

    dg_dir = repo_root / DEEP_DIR
    log = TransactionLog(dg_dir)
    if getattr(args, "verify", False):
        _verify_log(log)

    head = resolve_head(dg_dir)
    if head is None:
        print("Deep: rollback: No commits found in the repository.", file=sys.stderr)
        return

    with TransactionManager(dg_dir) as tx:
        head = resolve_head(dg_dir)
        revision = getattr(args, "commit", None)
        if revision:
            target: Optional[str] = resolve_commit(dg_dir, revision)
        else:
            target = _previous_position(log, get_current_branch(dg_dir), str(head))
        if target is None:
            print("Everything up-to-date. No previous state to rollback to.")
            return
        require_nothing_staged(repo_root)
        print(f"Restoring repository state to {Color.wrap(Color.YELLOW, target[:7])}...")
        switch_to_commit(repo_root, tx, "rollback", target, details=f"rollback to {target}")

    print(f"{Color.wrap(Color.SUCCESS, 'Rollback complete.')} HEAD is now at {target[:7]}")
    print(f"  To undo this rollback: deep reset --hard {str(head)[:7]}")
