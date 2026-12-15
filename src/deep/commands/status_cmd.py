"""
deep.commands.status_cmd
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
``deep status`` command implementation.
"""

from __future__ import annotations

import sys

from deep.core.errors import DeepCLIException
from deep.core.refs import get_current_branch, resolve_head
from deep.core.constants import DEEP_DIR
from deep.core.diff import index_changes, print_changes
from deep.core.repository import find_repo, operation_in_progress
from deep.core.status import compute_status
from deep.utils.ux import Color


def _commits(count: int) -> str:
    return f"{count} commit" + ("" if count == 1 else "s")


def run(args) -> None:  # type: ignore[no-untyped_def]
    """Execute the ``status`` command."""
    try:
        repo_root = find_repo()
        from deep.utils.logger import setup_repo_logging
        setup_repo_logging(repo_root)
    except FileNotFoundError as exc:
        print(f"Deep: error: {exc}", file=sys.stderr)
        raise DeepCLIException(1)

    dg_dir = repo_root / DEEP_DIR
    status = compute_status(repo_root)

    if getattr(args, "porcelain", False):
        # Porcelain format: <status_code> <path>
        for f in status.conflicted: print(f"UU {f}")
        for f in status.staged_new: print(f"A  {f}")
        for f in status.staged_modified: print(f"M  {f}")
        for f in status.staged_deleted: print(f"D  {f}")
        for f in status.modified: print(f" M {f}")
        for f in status.deleted: print(f" D {f}")
        for f in status.untracked: print(f"?? {f}")
        return

    # --- Human Readable Path ---
    branch = get_current_branch(dg_dir)
    if branch:
        print(f"On branch {Color.wrap(Color.CYAN, branch)}")
    else:
        head_sha = resolve_head(dg_dir)
        detached_msg = f"HEAD detached at {head_sha[:7]}" if head_sha else "HEAD detached"
        print(Color.wrap(Color.YELLOW, detached_msg))
    print()

    if getattr(args, "work", False):
        print(f"{Color.wrap(Color.CYAN, '--- Connected Development Workflow ---')}\n")
        
        # Current Branch
        print(f"Current branch: {Color.wrap(Color.CYAN, branch or 'detached')}\n")

        # Open Issues
        from deep.core.issue import IssueManager
        im = IssueManager(dg_dir)
        issues = im.list_issues()
        open_issues = [i for i in issues if i.status != "closed"]
        
        print(Color.wrap(Color.BOLD, "Open Issues:"))
        if not open_issues:
            print("  No open issues.")
        for i in open_issues:
            status_col = Color.GREEN if i.status == "open" else Color.YELLOW
            print(f"  #{i.id:<3} {i.title} ({Color.wrap(status_col, i.status.upper())})")
        print()

        # Open PRs
        from deep.core.pr import PRManager
        pm = PRManager(dg_dir)
        prs = pm.list_prs()
        open_prs = [p for p in prs if p.status == "open"]

        print(Color.wrap(Color.BOLD, "Open PRs:"))
        if not open_prs:
            print("  No open pull requests.")
        for p in open_prs:
            print(f"  #{p.id:<3} {p.head} \u2192 {p.base} (OPEN)")
        print()

        # Linked state
        linked_any = False
        print(Color.wrap(Color.BOLD, "Linked:"))
        for p in open_prs:
            if p.linked_issue:
                print(f"  Issue #{p.linked_issue} \u2190 PR #{p.id}")
                linked_any = True
        
        if not linked_any:
            print("  No active links.")
        print()
        return

    # Tracking info
    if status.remote:
        if status.ahead_count > 0 and status.behind_count > 0:
            print(f"Your branch and '{status.remote}/{status.remote_branch}' have diverged,")
            print(f"and have {status.ahead_count} and {status.behind_count} different commits each, respectively.")
        elif status.ahead_count > 0:
            print(f"Your branch is ahead of '{status.remote}/{status.remote_branch}' by {_commits(status.ahead_count)}.")
        elif status.behind_count > 0:
            print(f"Your branch is behind '{status.remote}/{status.remote_branch}' by {_commits(status.behind_count)}.")
        else:
            print(f"Your branch is up to date with '{status.remote}/{status.remote_branch}'.")
        print()

    found = operation_in_progress(dg_dir)
    if found:
        print(f"{found[0].capitalize()} of {found[1][:7]} in progress.")
        if status.conflicted:
            print("  (fix the conflicts and run 'deep add', then 'deep commit')")
        else:
            print("  (all conflicts fixed: run 'deep commit' to finish)")
        print(f"  (use 'deep {found[0]} --abort' to cancel it)\n")

    if status.conflicted:
        print(Color.wrap(Color.BOLD + Color.RED, "Unmerged files:"))
        for f in status.conflicted:
            print(f"  {Color.wrap(Color.RED, 'both modified: ' + f)}")
        print()

    has_staged = status.staged_new or status.staged_modified or status.staged_deleted
    has_unstaged = status.modified or status.deleted

    if has_staged:
        print(Color.wrap(Color.BOLD + Color.CYAN, "Changes to be committed:"))
        for f in status.staged_new:
            print(f"  {Color.wrap(Color.GREEN, 'new file:   ' + f)}")
        for f in status.staged_modified:
            print(f"  {Color.wrap(Color.GREEN, 'modified:   ' + f)}")
        for f in status.staged_deleted:
            print(f"  {Color.wrap(Color.GREEN, 'deleted:    ' + f)}")
        print()

    if has_unstaged:
        print(Color.wrap(Color.BOLD + Color.YELLOW, "Changes not staged for commit:"))
        for f in status.modified:
            print(f"  {Color.wrap(Color.RED, 'modified:   ' + f)}")
        for f in status.deleted:
            print(f"  {Color.wrap(Color.RED, 'deleted:    ' + f)}")
        print()

    if status.untracked:
        print(Color.wrap(Color.BOLD + Color.RED, "Untracked files:"))
        for f in status.untracked:
            print(f"  {Color.wrap(Color.RED, f)}")
        print()

    if getattr(args, "verbose", False) and has_staged:
        print(Color.wrap(Color.BOLD + Color.CYAN, "Changes to be committed (diff):"))
        print_changes(index_changes(repo_root))
        print()

    if not has_staged and not has_unstaged and not status.untracked and not status.conflicted and not found:
        print(Color.wrap(Color.GREEN, "nothing to commit, working tree clean"))
