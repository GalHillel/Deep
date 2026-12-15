"""
deep.core.pr
~~~~~~~~~~~~~~~~
Core logic for Pull Requests in Deep platform.
PRs are stored as JSON files in .deep/prs/<id>.json
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, asdict, field
from pathlib import Path
from typing import Dict, List, Optional, Any
from deep.utils.utils import AtomicWriter


@dataclass
class PRReply:
    author: str
    text: str
    created_at: str = field(default_factory=lambda: time.strftime("%Y-%m-%d %H:%M:%S"))

@dataclass
class PRThread:
    id: int
    author: str
    text: str
    created_at: str = field(default_factory=lambda: time.strftime("%Y-%m-%d %H:%M:%S"))
    resolved: bool = False
    replies: List[PRReply] = field(default_factory=list)

@dataclass
class PullRequest:
    id: int
    title: str
    head: str  # Source branch
    base: str  # Target branch
    status: str = "open" # open, merged, closed
    body: str = ""
    author: str = "unknown"
    github_id: Optional[int] = None
    github_url: Optional[str] = None
    threads: List[PRThread] = field(default_factory=list)
    reviews: Dict[str, Dict[str, Any]] = field(default_factory=dict) # author -> {status, comment, timestamp}
    requested_reviewers: List[str] = field(default_factory=list)
    approvals_required: int = 1
    created_at: str = field(default_factory=lambda: time.strftime("%Y-%m-%d %H:%M:%S"))
    updated_at: str = field(default_factory=lambda: time.strftime("%Y-%m-%d %H:%M:%S"))
    linked_issue: Optional[int] = None
    commits: List[str] = field(default_factory=list)
    merged_at: Optional[str] = None

    @property
    def unresolved_count(self) -> int:
        return len([t for t in self.threads if not t.resolved])

    def reviews_with(self, status: str) -> List[str]:
        return [author for author, review in self.reviews.items() if review["status"] == status]

    def approvals(self) -> List[str]:
        """Who approved. Requested reviewers count; others only if none of them did."""
        everyone = self.reviews_with("approved")
        requested = {name.lower() for name in self.requested_reviewers}
        return [name for name in everyone if name.lower() in requested] or everyone

    def merge_blockers(self) -> List[str]:
        """Why the review rules do not allow merging yet; empty when they do."""
        blockers = []
        objections = self.reviews_with("changes_requested")
        if objections:
            blockers.append(f"Changes requested by: {', '.join(objections)}")
        if len(self.approvals()) < self.approvals_required:
            blockers.append(f"Approvals: {len(self.approvals())}/{self.approvals_required}")
        if self.unresolved_count:
            blockers.append(f"{self.unresolved_count} unresolved threads")
        return blockers

class PRManager:
    """Manages Pull Requests for a repository."""

    def __init__(self, dg_dir: Path):
        self.dg_dir = dg_dir
        self.prs_dir = dg_dir / "prs"
        self.prs_dir.mkdir(parents=True, exist_ok=True)

    def _get_next_id(self) -> int:
        existing = list(self.prs_dir.glob("*.json"))
        if not existing:
            return 1
        ids = [int(p.stem) for p in existing if p.stem.isdigit()]
        return max(ids, default=0) + 1

    def create_pr(self, title: str, author: str, head: str, base: str, body: str = "", 
                  linked_issue: Optional[int] = None, commits: List[str] = None,
                  requested_reviewers: List[str] = None) -> PullRequest:
        prs = self.list_prs()
        next_id = max([p.id for p in prs], default=0) + 1
        
        # Normalize author and reviewers
        author = author.lower()
        if requested_reviewers:
            requested_reviewers = [r.strip().lower() for r in requested_reviewers if r.strip()]

        pr = PullRequest(
            id=next_id,
            title=title,
            author=author,
            head=head,
            base=base,
            body=body,
            status="open",
            linked_issue=linked_issue,
            commits=commits or [],
            requested_reviewers=requested_reviewers or []
        )
        self.save_issue_link(pr)
        self.save_pr(pr)
        
        # Timeline (PR)
        if pr.linked_issue:
            import deep.core.issue as issue_core
            im = issue_core.IssueManager(self.dg_dir)
            im.add_event(pr.linked_issue, pr.author, "PR_CREATED", f"Opened PR #{pr.id}: {pr.title}")
            
        return pr

    def save_issue_link(self, pr: PullRequest):
        """Link PR to issue if linked_issue is set."""
        if pr.linked_issue:
            import deep.core.issue as issue_core
            issue_manager = issue_core.IssueManager(self.dg_dir)
            issue_manager.link_pr(pr.linked_issue, pr.id)

    def save_pr(self, pr: PullRequest):
        path = self.prs_dir / f"{pr.id}.json"
        with AtomicWriter(path, mode="w") as f:
            f.write(json.dumps(asdict(pr), indent=2, ensure_ascii=False))

    def get_pr(self, pr_id: int) -> Optional[PullRequest]:
        path = self.prs_dir / f"{pr_id}.json"
        if not path.exists():
            return None
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
            # Reconstruct threads
            threads_data = data.pop("threads", [])
            threads = []
            for t in threads_data:
                replies_data = t.pop("replies", [])
                replies = [PRReply(**r) for r in replies_data]
                threads.append(PRThread(replies=replies, **t))
            
            data["threads"] = threads

            # Normalize and Migrate reviews (Part 7: Backward Compatibility)
            reviews_raw = data.get("reviews", {})
            reviews_final = {}
            migrated = False
            if isinstance(reviews_raw, list):
                # Migrating from old list format to dict
                migrated = True
                for r in reviews_raw:
                    author = r.get("author", "unknown").lower()
                    reviews_final[author] = {
                        "status": r.get("status", "commented"),
                        "comment": r.get("comment", ""),
                        "timestamp": r.get("timestamp", time.strftime("%Y-%m-%d %H:%M:%S"))
                    }
            elif isinstance(reviews_raw, dict):
                # Ensure all keys are lowercase
                for author, r in reviews_raw.items():
                    if author != author.lower():
                        migrated = True
                    reviews_final[author.lower()] = r
            
            data["reviews"] = reviews_final

            # Normalize requested_reviewers
            if "requested_reviewers" in data and data["requested_reviewers"]:
                orig_reviewers = data["requested_reviewers"]
                data["requested_reviewers"] = [r.lower() for r in data["requested_reviewers"]]
                if data["requested_reviewers"] != orig_reviewers:
                    migrated = True

            # Normalize author
            if "author" in data:
                orig_author = data["author"]
                data["author"] = data["author"].lower()
                if data["author"] != orig_author:
                    migrated = True

            pr = PullRequest(**data)
            if migrated:
                self.save_pr(pr)
            return pr

    def list_prs(self) -> List[PullRequest]:
        prs = []
        for p in self.prs_dir.glob("*.json"):
            try:
                pr = self.get_pr(int(p.stem))
                if pr:
                    prs.append(pr)
            except Exception:
                continue
        return sorted(prs, key=lambda x: x.id)

    def merge_pr(self, pr_id: int) -> PullRequest:
        """Merge the head branch into the base branch with a merge commit.

        If the base branch is checked out, the working directory follows, and
        must therefore be clean. Conflicts change nothing: they have to be
        resolved with ``deep merge`` first.
        """
        from deep.commands.merge_cmd import create_merge_commit
        from deep.core.merge import find_lca, merge_commits
        from deep.core.refs import get_branch, get_current_branch, update_branch_cas
        from deep.core.repository import switch_to_commit
        from deep.core.status import compute_status
        from deep.storage.index import read_index_no_lock
        from deep.storage.transaction import TransactionManager

        pr = self.get_pr(pr_id)
        if not pr:
            raise ValueError(f"PR #{pr_id} not found")
        if pr.status != "open":
            raise ValueError(f"PR #{pr_id} is already {pr.status}")
        repo_root, objects_dir = self.dg_dir.parent, self.dg_dir / "objects"

        with TransactionManager(self.dg_dir) as tx:
            head, base = get_branch(self.dg_dir, pr.head), get_branch(self.dg_dir, pr.base)
            if not head or not base:
                raise ValueError(f"Branch '{pr.base if head else pr.head}' does not exist")
            if find_lca(objects_dir, base, head) != head:  # otherwise it is merged already
                result = merge_commits(objects_dir, base, head)
                if result.conflicts:
                    raise ValueError(f"Merge conflicts in: {', '.join(c.path for c in result.conflicts)}")
                checked_out = get_current_branch(self.dg_dir) == pr.base
                if checked_out and compute_status(repo_root, index=read_index_no_lock(self.dg_dir)).is_dirty:
                    raise ValueError(f"'{pr.base}' is checked out and has uncommitted changes")
                message = f"Merge PR #{pr.id}: {pr.title}"
                merged = create_merge_commit(repo_root, result, [base, head], message)
                if checked_out:
                    switch_to_commit(repo_root, tx, "merge", merged, details=message)
                else:
                    tx.begin("merge", details=message, target_object_id=merged,
                             branch_ref=f"refs/heads/{pr.base}", previous_commit_sha=base)
                    update_branch_cas(self.dg_dir, pr.base, expected_sha=base, new_sha=merged)
                    tx.commit()
        return self.mark_merged(pr)

    def mark_merged(self, pr: PullRequest) -> PullRequest:
        """Record a finished merge and close the linked issue."""
        pr.status = "merged"
        pr.merged_at = pr.updated_at = time.strftime("%Y-%m-%d %H:%M:%S")
        self.save_pr(pr)
        if pr.linked_issue:
            from deep.core.issue import IssueManager
            issues = IssueManager(self.dg_dir)
            if issues.get_issue(pr.linked_issue):
                issues.close_issue(pr.linked_issue)
                issues.add_event(pr.linked_issue, "system", "PR_MERGED",
                                 f"Automatically closed by merging PR #{pr.id}", pr=pr.id)
        return pr

    def close_pr(self, pr_id: int) -> PullRequest:
        pr = self.get_pr(pr_id)
        if not pr:
            raise ValueError(f"PR #{pr_id} not found.")
        pr.status = "closed"
        pr.updated_at = time.strftime("%Y-%m-%d %H:%M:%S")
        self.save_pr(pr)
        return pr

    def reopen_pr(self, pr_id: int) -> PullRequest:
        pr = self.get_pr(pr_id)
        if not pr:
            raise ValueError(f"PR #{pr_id} not found.")
        pr.status = "open"
        pr.updated_at = time.strftime("%Y-%m-%d %H:%M:%S")
        self.save_pr(pr)
        return pr

    def add_thread(self, pr_id: int, author: str, text: str) -> PRThread:
        pr = self.get_pr(pr_id)
        if not pr: raise ValueError(f"PR #{pr_id} not found")
        
        author = author.lower()
        thread_id = len(pr.threads) + 1
        thread = PRThread(id=thread_id, author=author, text=text)
        pr.threads.append(thread)
        pr.updated_at = time.strftime("%Y-%m-%d %H:%M:%S")
        self.save_pr(pr)
        
        # Timeline Sync (Issue)
        if pr.linked_issue:
            import deep.core.issue as issue_core
            im = issue_core.IssueManager(self.dg_dir)
            im.add_event(pr.linked_issue, author, "COMMENT_ADDED", f"Added a comment to PR #{pr.id}")
            
        return thread

    def add_reply(self, pr_id: int, thread_id: int, author: str, text: str) -> PRReply:
        pr = self.get_pr(pr_id)
        if not pr: raise ValueError(f"PR #{pr_id} not found")
        
        author = author.lower()
        thread = next((t for t in pr.threads if t.id == thread_id), None)
        if not thread: raise ValueError(f"Thread #{thread_id} not found in PR #{pr_id}")
        
        reply = PRReply(author=author, text=text)
        thread.replies.append(reply)
        pr.updated_at = time.strftime("%Y-%m-%d %H:%M:%S")
        self.save_pr(pr)
        
        # Timeline Sync (Issue)
        if pr.linked_issue:
            import deep.core.issue as issue_core
            im = issue_core.IssueManager(self.dg_dir)
            im.add_event(pr.linked_issue, author, "REPLY_ADDED", f"Replied to a thread in PR #{pr.id}")
            
        return reply

    def resolve_thread(self, pr_id: int, thread_id: int):
        pr = self.get_pr(pr_id)
        if not pr: raise ValueError(f"PR #{pr_id} not found")
        
        thread = next((t for t in pr.threads if t.id == thread_id), None)
        if not thread: raise ValueError(f"Thread #{thread_id} not found in PR #{pr_id}")
        
        thread.resolved = True
        pr.updated_at = time.strftime("%Y-%m-%d %H:%M:%S")
        self.save_pr(pr)
        
        # Timeline Sync (Issue)
        if pr.linked_issue:
            import deep.core.issue as issue_core
            im = issue_core.IssueManager(self.dg_dir)
            im.add_event(pr.linked_issue, "system", "THREAD_RESOLVED", f"Resolved a thread in PR #{pr.id}")

    def add_review(self, pr_id: int, author: str, status: str, comment: str = ""):
        pr = self.get_pr(pr_id)
        if not pr: raise ValueError(f"PR #{pr_id} not found")
        
        author = author.lower()
        is_update = author in pr.reviews
        
        # Overwrite previous review by same author (Part 3)
        pr.reviews[author] = {
            "status": status,
            "comment": comment,
            "timestamp": time.strftime("%Y-%m-%d %H:%M:%S")
        }
        pr.updated_at = time.strftime("%Y-%m-%d %H:%M:%S")
        self.save_pr(pr)
        
        # Timeline Sync (Issue)
        if pr.linked_issue:
            import deep.core.issue as issue_core
            im = issue_core.IssueManager(self.dg_dir)
            event_type = "REVIEW_UPDATED" if is_update else "REVIEW_ADDED"
            im.add_event(pr.linked_issue, author, event_type, f"Reviewed PR #{pr.id} as {status.upper()}")
