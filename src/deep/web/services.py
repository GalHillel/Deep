"""
deep.web.services
~~~~~~~~~~~~~~~~~

What Deep Studio can do, independent of HTTP.

Every public method of :class:`DashboardService` returns plain data or raises
an exception; :mod:`deep.web.dashboard` turns both into JSON.
"""

from __future__ import annotations

import ast
import contextlib
import io
import os
import re
import shutil
import threading
from argparse import Namespace
from dataclasses import asdict
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from deep.core.constants import DEEP_DIR
from deep.core.diff import FileChange, index_changes, tree_changes, working_tree_changes
from deep.core.errors import DeepCLIException, DeepError
from deep.core.issue import IssueManager
from deep.core.pr import PRManager
from deep.core.refs import get_branch, get_current_branch, list_branches, list_tags, resolve_head, resolve_revision
from deep.core.status import compute_status
from deep.storage.objects import Commit, read_object

MAX_FILE = 2 * 1024 * 1024
MAX_COMMITS = 200
_SKIPPED = {".git", DEEP_DIR, "node_modules", "__pycache__", ".venv"}
_BOM = b"\xef\xbb\xbf"

# Commands print and use the current directory, which the threads share.
_command_lock = threading.Lock()


class StudioError(DeepError):
    """A request that cannot be carried out; the message is for the user."""


def _run(command: Callable[[Namespace], None], **args: Any) -> None:
    """Run a Deep command and turn its error output into an exception."""
    output, errors = io.StringIO(), io.StringIO()
    with _command_lock, contextlib.redirect_stderr(errors), contextlib.redirect_stdout(output):
        try:
            command(Namespace(**args))
        except DeepCLIException as exc:
            if exc.code:
                text = re.sub(r"\x1b\[[0-9;]*m", "", errors.getvalue() or output.getvalue()).strip()
                raise StudioError(re.sub(r"^Deep: (error: )?", "", text) or "The command failed") from None


def _done(**data: Any) -> Dict[str, Any]:
    return {"success": True, "status": "success", **data}


class DashboardService:
    """Operations on one repository."""

    def __init__(self, dg_dir: Path, repo_root: Path):
        self.dg_dir = dg_dir
        self.repo_root = repo_root.resolve()
        self.objects_dir = dg_dir / "objects"
        self.pr_manager = PRManager(dg_dir)
        self.issue_manager = IssueManager(dg_dir)

    # ── Files ────────────────────────────────────────────────────────

    def _path(self, path: Any) -> Path:
        """Absolute path of a repository file; never outside, never in ``.deep``."""
        if not isinstance(path, str) or not path.strip("/\\ "):
            raise StudioError("A path is required")
        full = (self.repo_root / path.replace("\\", "/").lstrip("/")).resolve()
        try:
            parts = full.relative_to(self.repo_root).parts
        except ValueError:
            raise PermissionError("Path traversal denied") from None
        if not parts or any(part.lower() in (".git", DEEP_DIR) for part in parts):
            raise PermissionError("This path is not accessible")
        return full

    def get_tree(self) -> Dict[str, Any]:
        tree: Dict[str, Any] = {}
        for root, dirs, files in os.walk(self.repo_root):
            dirs[:] = sorted(d for d in dirs if d not in _SKIPPED)
            rel = Path(root).relative_to(self.repo_root)
            level = tree
            for part in rel.parts:
                level = level[part]["children"]
            for name in dirs:
                level[name] = {"_type": "dir", "children": {}}
            for name in files:
                level[name] = {"_type": "file", "path": (rel / name).as_posix()}
        return {"tree": tree}

    def get_file(self, path: str) -> Dict[str, Any]:
        full = self._path(path)
        if full.is_dir():
            raise StudioError("Cannot open a directory in the editor")
        if not full.exists():
            raise StudioError(f"File not found: {path}")
        if full.stat().st_size > MAX_FILE:
            return {"content": "File too large to display (over 2 MB).", "isBinary": True}
        data = full.read_bytes()
        try:
            if b"\0" in data:
                raise ValueError
            return {"content": data.decode("utf-8-sig"), "isBinary": False}
        except ValueError:
            return {"content": "This file is not UTF-8 text.", "isBinary": True}

    def save_file(self, path: str, content: str) -> Dict[str, Any]:
        """Write a text file, keeping its line endings and byte order mark."""
        full = self._path(path)
        if not isinstance(content, str):
            raise StudioError("Content is required")
        data = content.replace("\r\n", "\n").encode("utf-8")
        if full.exists():
            if self.get_file(path)["isBinary"]:
                raise StudioError("Only UTF-8 text files up to 2 MB can be edited here")
            old = full.read_bytes()
            if old.count(b"\r\n") * 2 > old.count(b"\n"):
                data = data.replace(b"\n", b"\r\n")
            if old.startswith(_BOM):
                data = _BOM + data
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_bytes(data)
        return _done(path=path)

    def create_item(self, path: str, item_type: str) -> Dict[str, Any]:
        full = self._path(path)
        if full.exists():
            raise StudioError(f"'{path}' already exists")
        if item_type == "folder":
            full.mkdir(parents=True)
        elif item_type == "file":
            full.parent.mkdir(parents=True, exist_ok=True)
            full.touch()
        else:
            raise StudioError(f"Unknown item type: {item_type}")
        return _done(path=path)

    def rename_item(self, path: str, new_name: str) -> Dict[str, Any]:
        old = self._path(path)
        if not new_name or re.search(r'[\\/:*?"<>|]', new_name):
            raise StudioError("The new name is not valid")
        new = self._path((old.parent.relative_to(self.repo_root) / new_name).as_posix())
        if not old.exists():
            raise StudioError(f"File not found: {path}")
        if new.exists() and not os.path.samefile(old, new):
            raise StudioError(f"'{new_name}' already exists")
        old.rename(new)
        return _done(old_path=path, new_path=new.relative_to(self.repo_root).as_posix())

    def delete_item(self, path: str) -> Dict[str, Any]:
        full = self._path(path)
        if full.is_dir():
            shutil.rmtree(full)
        elif full.exists():
            full.unlink()
        return _done()

    # ── Status, staging and commits ──────────────────────────────────

    def get_status(self) -> Dict[str, Any]:
        status = compute_status(self.repo_root)
        return {
            "repo_path": self.repo_root.name,
            "branch": get_current_branch(self.dg_dir) or "DETACHED",
            "modified": status.modified,
            "untracked": status.untracked,
            "deleted": status.deleted,
            "staged": sorted({*status.staged_new, *status.staged_modified, *status.staged_deleted}),
        }

    def stage(self, path: str) -> Dict[str, Any]:
        from deep.commands.add_cmd import run
        _run(run, files=[str(self._path(path))])
        return _done()

    def unstage(self, path: str) -> Dict[str, Any]:
        """Put the version of the last commit back into the index."""
        from deep.core.worktree import commit_files, make_entry
        from deep.storage.index import read_index_no_lock, write_index_no_lock
        from deep.storage.transaction import TransactionManager
        name = self._path(path).relative_to(self.repo_root).as_posix()
        with TransactionManager(self.dg_dir):  # takes the locks
            committed = commit_files(self.objects_dir, resolve_head(self.dg_dir)).get(name)
            index = read_index_no_lock(self.dg_dir)
            if committed is None:
                index.entries.pop(name, None)
            else:
                index.entries[name] = make_entry(name, committed[1], committed[0])
            write_index_no_lock(self.dg_dir, index)
        return _done()

    def unstage_all(self) -> Dict[str, Any]:
        from deep.commands.reset_cmd import run
        _run(run, commit="HEAD")
        return _done()

    def discard(self, path: str) -> Dict[str, Any]:
        """Undo unstaged changes of a file; an untracked file is deleted."""
        full = self._path(path)
        name = full.relative_to(self.repo_root).as_posix()
        if name in compute_status(self.repo_root).untracked:
            full.unlink()
        else:
            from deep.commands.checkout_cmd import run
            _run(run, target="--", paths=[str(full)])
        return _done()

    def discard_all(self) -> Dict[str, Any]:
        """Go back to the last commit and delete untracked files."""
        untracked = compute_status(self.repo_root).untracked
        self.reset("HEAD", hard=True)
        for name in untracked:
            full = self.repo_root / name
            if full.is_dir() and not full.is_symlink():
                shutil.rmtree(full)
            elif os.path.lexists(full):
                full.unlink()
        return _done()

    def reset(self, sha: str, hard: bool = False) -> Dict[str, Any]:
        from deep.commands.reset_cmd import run
        _run(run, commit=sha, hard=hard)
        return _done()

    def commit(self, message: str, amend: bool = False, filepath: Optional[str] = None,
               content: Optional[str] = None) -> Dict[str, Any]:
        """Commit what is staged; optionally save and stage one file first."""
        from deep.commands.commit_cmd import run
        if not message or not message.strip():
            raise StudioError("A commit message is required")
        if filepath and content is not None:
            self.save_file(filepath, content)
            self.stage(filepath)
        _run(run, message=message, amend=bool(amend))
        return _done(sha=resolve_head(self.dg_dir))

    def stash_push(self, message: str = "") -> Dict[str, Any]:
        from deep.core.stash import save_stash
        with _command_lock:
            if save_stash(self.repo_root, message or None) is None:
                raise StudioError("There are no changes to stash")
        return _done()

    def stash_pop(self) -> Dict[str, Any]:
        from deep.commands.stash_cmd import run
        _run(run, action="pop")
        return _done()

    def suggest_message(self) -> Dict[str, Any]:
        from deep.ai.assistant import Assistant
        suggestion = Assistant(self.repo_root).commit_message()
        if suggestion is None:
            raise StudioError("Nothing is staged")
        title, _, body = suggestion.text.partition("\n")
        return {"title": title, "body": body.strip()}

    # ── Branches and history ─────────────────────────────────────────

    def get_branches(self) -> List[str]:
        return list_branches(self.dg_dir)

    def checkout(self, name: str) -> Dict[str, Any]:
        """Switch branches. Local changes that would be lost stop it."""
        from deep.commands.checkout_cmd import run
        if not name:
            raise StudioError("A branch is required")
        _run(run, target=name)
        return _done(branch=name)

    def create_branch(self, name: str) -> Dict[str, Any]:
        from deep.commands.branch_cmd import run
        if not name:
            raise StudioError("A name is required")
        _run(run, name=name)
        return _done(branch=name)

    def merge(self, branch: str) -> Dict[str, Any]:
        from deep.commands.merge_cmd import run
        if not branch:
            raise StudioError("A branch is required")
        _run(run, branch=branch)
        return _done(message=f"Merged {branch}")

    def get_graph(self) -> Dict[str, Any]:
        """The newest commits of all branches, children before parents."""
        from deep.core.dag import CommitDag
        refs = {f"branch:{name}": get_branch(self.dg_dir, name) for name in list_branches(self.dg_dir)}
        refs.update({f"tag:{name}": resolve_revision(self.dg_dir, name) for name in list_tags(self.dg_dir)})
        refs["HEAD"] = resolve_head(self.dg_dir)
        refs = {name: sha for name, sha in refs.items() if sha}
        commits: List[Dict[str, Any]] = []
        for sha in CommitDag(self.dg_dir).walk(sha for name, sha in refs.items() if not name.startswith("tag:")):
            if len(commits) == MAX_COMMITS:
                break
            commit = self._commit(sha)
            commits.append({"sha": sha, "author": commit.author, "message": commit.message,
                            "parents": commit.parent_shas, "timestamp": commit.timestamp})
        return {"commits": commits, "refs": refs}

    def _commit(self, sha: str) -> Commit:
        commit = read_object(self.objects_dir, sha)
        if not isinstance(commit, Commit):
            raise StudioError(f"{sha} is not a commit")
        return commit

    def _changes(self, sha: str) -> List[FileChange]:
        """What a commit changed, relative to its first parent."""
        parents = self._commit(sha).parent_shas
        return tree_changes(self.dg_dir, parents[0] if parents else None, sha)

    def get_commit(self, sha: str) -> Dict[str, Any]:
        """Metadata and changed files."""
        commit, changes = self._commit(sha), self._changes(sha)
        files = []
        for change in changes:
            added, deleted = change.counts()
            kind = "added" if change.old is None else "deleted" if change.new is None else "modified"
            files.append({"path": change.path, "added": added, "deleted": deleted, "type": kind})

        return {"sha": sha, "author": commit.author, "message": commit.message, "timestamp": commit.timestamp,
                "parents": commit.parent_shas, "files": files}

    def get_diff(self, sha: Optional[str] = None, path: Optional[str] = None) -> Dict[str, Any]:
        """Diff of a commit, or of everything uncommitted; optionally one file."""
        if sha:
            changes = self._changes(sha)
        else:
            changes = working_tree_changes(self.repo_root) + index_changes(self.repo_root)
        return {"diff": "".join(c.text for c in changes if path is None or c.path == path)}

    # ── Pull requests and issues (local) ─────────────────────────────

    @staticmethod
    def _serialize(item: Any) -> Dict[str, Any]:
        data = asdict(item)
        data["state"] = data.get("status", "").upper()
        data.setdefault("desc", data.get("body", ""))
        data.setdefault("events", [])
        data.setdefault("linked_prs", [])
        if isinstance(data.get("reviews"), dict):
            data["reviews"] = [{"reviewer": author, "state": review.get("status", "commented").upper(),
                                "comment": review.get("comment", ""), "timestamp": review.get("timestamp", "")}
                               for author, review in data["reviews"].items()]
            data["isApproved"] = not item.merge_blockers()
        return data

    @staticmethod
    def _id(value: Any) -> int:
        try:
            return int(value)
        except (TypeError, ValueError):
            raise StudioError("A numeric ID is required") from None

    def _me(self) -> str:
        from deep.commands.pr_cmd import get_author
        return get_author(self.repo_root)

    def get_prs(self) -> Dict[str, Any]:
        return {"prs": [self._serialize(pr) for pr in self.pr_manager.list_prs()]}

    def get_issues(self) -> Dict[str, Any]:
        return {"issues": [self._serialize(issue) for issue in self.issue_manager.list_issues()]}

    def create_pr(self, data: Dict[str, Any]) -> Dict[str, Any]:
        head, base = data.get("head") or "", data.get("base") or "main"
        for branch in (head, base):
            if not get_branch(self.dg_dir, branch):
                raise StudioError(f"Branch '{branch}' does not exist")
        if head == base:
            raise StudioError("A pull request needs two different branches")
        pr = self.pr_manager.create_pr(
            title=data.get("title") or f"Merge {head} into {base}", author=self._me(), head=head, base=base,
            body=data.get("desc") or data.get("body") or "",
            linked_issue=self._id(data["issue_id"]) if data.get("issue_id") else None,
            requested_reviewers=[r.strip() for r in (data.get("reviewers") or "").split(",") if r.strip()])
        return _done(id=pr.id)

    def review_pr(self, data: Dict[str, Any]) -> Dict[str, Any]:
        state = str(data.get("state", "")).lower()
        if state not in ("approved", "changes_requested", "commented"):
            raise StudioError(f"Unknown review state: {state or 'none'}")
        self.pr_manager.add_review(self._id(data.get("pr_id")), self._me(), state, data.get("comment") or "")
        return _done()

    def merge_pr(self, data: Dict[str, Any]) -> Dict[str, Any]:
        pr_id = self._id(data.get("pr_id"))
        pr = self.pr_manager.get_pr(pr_id)
        if pr is None:
            raise StudioError(f"PR #{pr_id} not found")
        blockers = pr.merge_blockers()
        if blockers:
            raise StudioError("Cannot merge: " + "; ".join(blockers))
        with _command_lock:
            self.pr_manager.merge_pr(pr_id)
        return _done()

    def comment_pr(self, data: Dict[str, Any]) -> Dict[str, Any]:
        self.pr_manager.add_thread(self._id(data.get("pr_id")), self._me(), data.get("text") or "")
        return _done()

    def reply_pr(self, data: Dict[str, Any]) -> Dict[str, Any]:
        self.pr_manager.add_reply(self._id(data.get("pr_id")), self._id(data.get("thread_id")), self._me(),
                                  data.get("text") or "")
        return _done()

    def resolve_pr(self, data: Dict[str, Any]) -> Dict[str, Any]:
        self.pr_manager.resolve_thread(self._id(data.get("pr_id")), self._id(data.get("thread_id")))
        return _done()

    def create_issue(self, data: Dict[str, Any]) -> Dict[str, Any]:
        issue = self.issue_manager.create_issue(
            title=data.get("title") or "Untitled", description=data.get("body") or "",
            type=data.get("type") or "task", author=self._me(), priority=data.get("priority") or "Medium")
        return _done(id=issue.id)

    def manage_issue(self, data: Dict[str, Any]) -> Dict[str, Any]:
        actions = {"close": self.issue_manager.close_issue, "reopen": self.issue_manager.reopen_issue}
        if data.get("action") not in actions:
            raise StudioError("Unknown action")
        actions[data["action"]](self._id(data.get("issue_id")))
        return _done()


# ── Editor helpers ───────────────────────────────────────────────────
# Completion and go-to-definition need jedi, formatting Python needs autopep8:
# ``pip install deep-vcs[studio]``. Without them they do nothing.

def format_code(code: str, language: str) -> Dict[str, Any]:
    if language == "json":
        import json
        try:
            return _done(formatted=json.dumps(json.loads(code), indent=4, ensure_ascii=False) + "\n")
        except ValueError as exc:
            raise StudioError(f"Invalid JSON: {exc}") from None
    if language == "python":
        try:
            import autopep8  # type: ignore[import-not-found]
        except ImportError:
            raise StudioError("Formatting Python needs autopep8: pip install deep-vcs[studio]") from None
        return _done(formatted=autopep8.fix_code(code))
    raise StudioError(f"No formatter for {language or 'this language'}")


def analyze_code(code: str, language: str) -> Dict[str, Any]:
    """Syntax errors of Python code, in the form the editor expects."""
    diagnostics = []
    if language == "python":
        try:
            ast.parse(code)
        except SyntaxError as exc:
            diagnostics.append({"line": exc.lineno or 1, "column": exc.offset or 1, "message": exc.msg, "severity": 8})
        except ValueError as exc:
            diagnostics.append({"line": 1, "column": 1, "message": str(exc), "severity": 8})
    return _done(diagnostics=diagnostics)


def _script(data: Dict[str, Any]) -> Any:
    try:
        import jedi  # type: ignore[import-not-found]
    except ImportError:
        return None
    return jedi.Script(data.get("code") or "")


def complete_code(data: Dict[str, Any]) -> Dict[str, Any]:
    script = _script(data)
    if script is None:
        return _done(completions=[])
    kinds = {"class": 5, "function": 1, "instance": 4, "module": 8, "keyword": 17, "statement": 4, "param": 4}
    found = script.complete(data.get("line") or 1, max(0, (data.get("column") or 1) - 1))
    return _done(completions=[{"label": c.name, "kind": kinds.get(c.type, 9), "insertText": c.name,
                               "detail": c.type, "documentation": ""} for c in found[:100]])


def find_definition(data: Dict[str, Any]) -> Dict[str, Any]:
    script = _script(data)
    names = script.goto(data.get("line") or 1, max(0, (data.get("column") or 1) - 1)) if script else []
    here = [n for n in names if n.module_path is None and n.line]
    return _done(definition={"line": here[0].line, "column": here[0].column + 1} if here else None)
