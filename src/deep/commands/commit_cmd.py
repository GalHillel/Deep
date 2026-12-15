"""
deep.commands.commit_cmd
~~~~~~~~~~~~~~~~~~~~~~~~
Deep ``commit`` command implementation.
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from typing import List, Optional, Tuple

from deep.core.constants import DEEP_DIR
from deep.core.errors import DeepCLIException, DeepError
from deep.core.hooks import run_hook
from deep.core.identity import author_identity, commit_time
from deep.core.refs import (get_current_branch, is_ancestor, resolve_head, update_branch_no_lock,
                            update_head_no_lock)
from deep.core.repository import clear_merge_state, find_repo, operation_in_progress, read_pseudo_ref
from deep.core.worktree import build_tree, index_files
from deep.storage.index import DeepIndex, read_index, read_index_no_lock
from deep.storage.objects import Commit, read_object

_ISSUE_PATTERNS = (
    (re.compile(r"(?i)\bfix(?:es|ed)?\s+#(\d+)"), "fixed"),
    (re.compile(r"(?i)\bcloses?\s+#(\d+)"), "closed"),
    (re.compile(r"(?i)\bresolves?\s+(?:issue\s+)?#(\d+)"), "resolved"),
)


def _fail(message: str) -> DeepCLIException:
    print(f"Deep: error: {message}", file=sys.stderr)
    return DeepCLIException(1)


def _auto_stage(repo_root: Path, dg_dir: Path) -> None:
    """Stage modified and deleted tracked files (``commit -a``)."""
    from deep.commands.add_cmd import stage_files
    from deep.core.status import compute_status
    from deep.storage.index import add_multiple_to_index, remove_multiple_from_index
    from deep.storage.transaction import TransactionManager

    with TransactionManager(dg_dir) as tx:
        index = read_index_no_lock(dg_dir)
        status = compute_status(repo_root, index=index)
        if not status.modified and not status.deleted:
            return
        staged = stage_files(repo_root, index, status.modified)
        tx.begin("add", details="commit -a")
        if status.deleted:
            remove_multiple_from_index(dg_dir, status.deleted)
        if staged:
            add_multiple_to_index(dg_dir, staged)
        tx.commit()
    print(f"Deep: Auto-staged {len(status.modified)} modified and {len(status.deleted)} deleted files.")


def _check_conflicts(index: DeepIndex) -> None:
    conflicts = index.conflicts()
    if conflicts:
        listing = "\n".join(f"  {p}" for p in conflicts)
        raise _fail("cannot commit, these files still have merge conflicts:\n"
                    f"{listing}\nEdit them and mark them as resolved with 'deep add <file>'.")


def _merge_parent(dg_dir: Path, head: Optional[str]) -> Optional[str]:
    """The commit being merged, unless that merge was already committed."""
    merge_head = read_pseudo_ref(dg_dir, "MERGE_HEAD")
    if not merge_head or not head:
        return None
    if is_ancestor(dg_dir / "objects", merge_head, head):
        clear_merge_state(dg_dir)  # left over from a crash after the commit
        return None
    return merge_head


def _pick_in_progress(dg_dir: Path) -> Optional[Tuple[str, str]]:
    """The cherry-pick or revert that this commit finishes."""
    found = operation_in_progress(dg_dir)
    if found is None and any(read_pseudo_ref(dg_dir, n) for n in ("CHERRY_PICK_HEAD", "REVERT_HEAD")):
        clear_merge_state(dg_dir)  # left over from a crash after the commit
    return found if found and found[0] != "merge" else None


def _default_message(args, dg_dir: Path, amended: Optional[Commit]) -> str:
    if amended is not None:
        return amended.message
    if operation_in_progress(dg_dir) is None:
        return ""
    try:
        return (dg_dir / "MERGE_MSG").read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""


def _suggest_message(repo_root: Path) -> str:
    from deep.ai.assistant import Assistant
    suggestion = Assistant(repo_root).commit_message()
    if suggestion is None:
        raise _fail("nothing is staged, so no message can be suggested.")
    print("\n".join(["Deep: suggested message:", "---", suggestion.text, "---", *suggestion.details]))
    try:
        answer = input("Use this commit message? [y/N]: ")
    except EOFError:
        answer = ""
    if answer.strip().lower() != "y":
        print("Commit aborted.", file=sys.stderr)
        raise DeepCLIException(1)
    return suggestion.text


def _get_message(args, repo_root: Path, dg_dir: Path, amended: Optional[Commit]) -> str:
    message = getattr(args, "message", None)
    message_file = getattr(args, "file", None)
    if message_file and not message:
        try:
            message = (sys.stdin.read() if message_file == "-"
                       else Path(message_file).read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeDecodeError) as e:
            raise _fail(f"cannot read the message from '{message_file}': {e}")
        message = message.strip("\r\n")
    if not message and getattr(args, "ai", False):
        message = _suggest_message(repo_root)
    if not message:
        default = _default_message(args, dg_dir, amended)
        if default and not sys.stdin.isatty():
            message = default if amended else "".join(
                line for line in default.splitlines(True) if not line.startswith("#"))
            message = message.strip("\n")
        else:
            from deep.utils.ux import prompt_for_editor
            message = prompt_for_editor(default)
    if not message.strip():
        raise _fail("the commit message is empty.")
    return message.replace("\r\n", "\n")


def _sign(dg_dir: Path, commit: Commit) -> None:
    from deep.core.security import CommitSigner, KeyManager
    keys = KeyManager(dg_dir)
    if keys.get_active_key() is None:
        keys.generate_key()
    digest, key_id = CommitSigner(keys).sign(commit.serialize_content())
    commit.signature = f"SIG:{key_id}:{digest}"


def make_commit(objects_dir: Path, tree_sha: str, parents: List[str], message: str,
                identity: str, *, author: Optional[str] = None,
                author_time: Optional[int] = None, author_timezone: Optional[str] = None) -> Commit:
    """A commit object for a tree. Author data defaults to the committer's.

    Nothing is added that Git would not write, so the same commit has the same
    ID in both.
    """
    now, timezone = commit_time()
    for parent in parents:
        if not isinstance(read_object(objects_dir, parent), Commit):
            raise DeepError(f"parent {parent} is not a commit")
    commit = Commit(
        tree_sha=tree_sha, parent_shas=list(parents), message=message.strip("\n") + "\n",
        author=author or identity, committer=identity,
        timestamp=now if author_time is None else author_time,
        timezone=author_timezone or timezone,
    )
    if (commit.timestamp, commit.timezone) != (now, timezone):
        commit.committer_timestamp, commit.committer_timezone = now, timezone
    return commit


def run(args) -> None:
    """Execute the ``commit`` command."""
    try:
        repo_root = find_repo()
    except FileNotFoundError as exc:
        raise _fail(str(exc))

    dg_dir = repo_root / DEEP_DIR
    objects_dir = dg_dir / "objects"
    amend = getattr(args, "amend", False)
    allow_empty = getattr(args, "allow_empty", False)

    if getattr(args, "all", False):
        _auto_stage(repo_root, dg_dir)

    def check(index: DeepIndex) -> "tuple[Optional[str], Optional[str], str]":
        """Head, commit being merged and new tree; stops if there is nothing to do."""
        _check_conflicts(index)
        head = resolve_head(dg_dir)
        if amend and not head:
            raise _fail("you have nothing to amend.")
        if not index.entries and not head and not allow_empty:
            raise _fail("nothing to commit (no staged changes).")
        merging = _merge_parent(dg_dir, head)
        if amend and merging:
            raise _fail("you are in the middle of a merge: cannot amend.")
        pick = _pick_in_progress(dg_dir)
        if amend and pick:
            raise _fail(f"you are in the middle of a {pick[0]}: cannot amend.")
        tree = build_tree(objects_dir, index_files(index))
        if head and not (allow_empty or amend or merging):
            if read_object(objects_dir, head).tree_sha == tree:
                print("No changes to commit.")
                raise DeepCLIException(1)
        return head, merging, tree

    head, _, _ = check(read_index(dg_dir))
    amended = read_object(objects_dir, head) if amend else None
    message = _get_message(args, repo_root, dg_dir, amended)
    name, email = author_identity(repo_root, warn=True)
    identity = f"{name} <{email}>"

    # Hooks may stage files themselves, so they run before any lock is taken.
    from deep.plugins.plugin import PluginManager
    run_hook(dg_dir, "pre-commit", args=[message])
    plugins = PluginManager(dg_dir)
    plugins.discover()
    plugins.run_hooks("pre-commit", repo_root=repo_root, message=message)

    from deep.core.audit import AuditLog
    from deep.core.telemetry import TelemetryCollector, Timer
    from deep.storage.transaction import TransactionManager

    branch = get_current_branch(dg_dir)
    with TransactionManager(dg_dir, branch_name=branch) as tx, Timer(TelemetryCollector(dg_dir), "commit"):
        if get_current_branch(dg_dir) != branch:
            raise DeepError("another process switched the branch; please try again")
        before = head
        head, merging, tree_sha = check(read_index_no_lock(dg_dir))
        if amended is not None and head != before:
            raise DeepError("another process committed to this branch; please try again")

        if amended is not None:
            commit = make_commit(objects_dir, tree_sha, amended.parent_shas, message, identity,
                                 author=amended.author, author_time=amended.timestamp,
                                 author_timezone=amended.timezone)
        else:
            parents = [p for p in (head, merging) if p]
            pick = _pick_in_progress(dg_dir)
            picked = read_object(objects_dir, pick[1]) if pick and pick[0] == "cherry-pick" else None
            if picked:  # the change is still its author's
                commit = make_commit(objects_dir, tree_sha, parents, message, identity, author=picked.author,
                                     author_time=picked.timestamp, author_timezone=picked.timezone)
            else:
                commit = make_commit(objects_dir, tree_sha, parents, message, identity)
        if getattr(args, "sign", False):
            _sign(dg_dir, commit)
        commit_sha = commit.write(objects_dir)

        if os.environ.get("DEEP_CRASH_TEST") == "BEFORE_REF_UPDATE":
            raise RuntimeError("Deep: simulated crash before ref update")
        tx.begin(
            operation="commit",
            details=message,
            target_object_id=commit_sha,
            branch_ref=branch or "HEAD",
            previous_commit_sha=head or "",
        )
        if os.environ.get("DEEP_CRASH_TEST") == "AFTER_BEGIN_BEFORE_REF":
            raise RuntimeError("Deep: simulated crash after WAL begin")
        if branch:
            update_branch_no_lock(dg_dir, branch, commit_sha)
        else:
            update_head_no_lock(dg_dir, commit_sha)
        tx.commit()
        clear_merge_state(dg_dir)

    _link_issues(dg_dir, message, commit_sha)
    AuditLog(dg_dir).record(name, "commit", ref=branch or "HEAD", sha=commit_sha)
    signed = " (signed ✅)" if commit.signature else ""
    print(f"[{branch or 'detached HEAD'} {commit_sha[:7]}] {message.splitlines()[0]}{signed}")

    # The commit exists now: a failing hook is reported but cannot undo it.
    try:
        plugins.run_hooks("post-commit", repo_root=repo_root, sha=commit_sha, message=message)
        run_hook(dg_dir, "post-commit", args=[commit_sha, message])
    except Exception as e:
        print(f"Deep: warning: post-commit hook: {e}", file=sys.stderr)


def _link_issues(dg_dir: Path, message: str, commit_sha: str) -> None:
    """Close local issues named as "fix #12" in the message."""
    found = {int(m.group(1)): action for pattern, action in _ISSUE_PATTERNS
             for m in pattern.finditer(message)}
    if not found:
        return
    from deep.core.issue import IssueManager
    issues = IssueManager(dg_dir)
    for number, action in found.items():
        issue = issues.get_issue(number)
        if not issue:
            continue
        issues.add_timeline_event(number, "commit_linked", sha=commit_sha)
        issues.add_timeline_event(number, "closed", reason=f"Commit {commit_sha[:7]} {action}")
        issue = issues.get_issue(number)
        issue.status = "closed"
        issues.save_issue(issue)
        print(f"✔ Linked Issue #{number} {action} automatically")
