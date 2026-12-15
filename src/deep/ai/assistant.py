"""
deep.ai.assistant
~~~~~~~~~~~~~~~~~

Suggestions from fixed rules.

There is no language model here and nothing leaves the machine: the rules look
at paths, diffs and the syntax tree of Python files.
"""

from __future__ import annotations

import ast
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import List, Optional, Set, Tuple

from deep.core.constants import DEEP_DIR
from deep.core.diff import FileChange, index_changes
from deep.core.refs import resolve_commit
from deep.storage.index import read_index

_DOC_SUFFIXES = {".md", ".rst", ".txt", ".adoc"}
_BUILD_FILES = {"pyproject.toml", "setup.py", "setup.cfg", "requirements.txt", "package.json", "package-lock.json",
                "makefile", "dockerfile", ".gitignore", ".deepignore", "cargo.toml", "go.mod"}
_CONTAINERS = {"src", "lib", "app", "packages", "source"}
_FIX_WORDS = re.compile(r"\b(fix(e[sd])?|bug|crash|regression)\b", re.IGNORECASE)
_SECRETS = (
    re.compile(r"(?i)(password|passwd|secret|api[_-]?key|token|credential)s?['\"]?\s*[:=]\s*['\"][^'\"\s]{10,}['\"]"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\b(AKIA[0-9A-Z]{16}|gh[pousr]_[A-Za-z0-9]{36,}|[sp]k_live_[A-Za-z0-9]{20,})\b"),
)
_LEFTOVERS = (
    (re.compile(r"\b(breakpoint\(\)|pdb\.set_trace\(\)|debugger;|console\.log\()"), "debugging statement"),
    (re.compile(r"\b(TODO|FIXME|XXX)\b"), "TODO marker"),
    (re.compile(r"^(<{7}|>{7}) "), "conflict marker"),
)
LARGE_FILE = 5 * 1024 * 1024


@dataclass
class Suggestion:
    text: str
    details: List[str] = field(default_factory=list)


def _added_lines(change: FileChange) -> List[Tuple[int, str]]:
    """Line numbers and text of what a change adds."""
    found, number = [], 0
    if change.binary:
        return found
    for raw in change.hunks():
        line = raw.decode("utf-8", "replace").rstrip("\r\n")
        header = re.match(r"@@ -\S+ \+(\d+)", line)
        if header:
            number = int(header.group(1))
        elif line.startswith("+"):
            found.append((number, line[1:]))
            number += 1
        elif line.startswith(" "):
            number += 1
    return found


def _symbols(data: Optional[bytes]) -> Optional[Set[str]]:
    """Functions and classes of a Python file; None if it does not parse."""
    try:
        tree = ast.parse(data or b"")
    except (SyntaxError, ValueError):
        return None
    names = set()
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
            if isinstance(node, ast.ClassDef):
                names.update(f"{node.name}.{item.name}" for item in node.body
                             if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)))
    return names


def _symbol_changes(change: FileChange) -> Tuple[List[str], List[str]]:
    if not change.path.endswith(".py"):
        return [], []
    old, new = (_symbols(side.data if side else None) for side in (change.old, change.new))
    if old is None or new is None:
        return [], []
    return sorted(new - old), sorted(old - new)


def _area(path: str) -> str:
    """"docs", "test", "build" or "code"."""
    p = PurePosixPath(path.lower())
    if any(part in ("test", "tests") for part in p.parts[:-1]) or re.match(r"test_|.*(_test|\.test|\.spec)\.", p.name):
        return "test"
    if p.name in _BUILD_FILES or p.parts[0] in (".github", ".circleci"):
        return "build"
    return "docs" if p.suffix in _DOC_SUFFIXES else "code"


def change_type(changes: List[FileChange]) -> str:
    """A Conventional Commits type for a set of changes."""
    areas = {_area(c.path) for c in changes}
    code = [c for c in changes if _area(c.path) == "code"]
    if not code:
        return "test" if "test" in areas else "build" if "build" in areas else "docs"
    if any(_FIX_WORDS.search(line) for c in code for _, line in _added_lines(c)):
        return "fix"
    if any(c.old is None for c in code) or any(_symbol_changes(c)[0] for c in code):
        return "feat"
    return "refactor"


def _scope(changes: List[FileChange]) -> str:
    """The directory most changes are in, below containers such as ``src``."""
    scopes: Counter = Counter()
    for change in changes:
        parts = [p for p in PurePosixPath(change.path).parts[:-1] if p not in _CONTAINERS]
        if parts:
            scopes[parts[-1]] += sum(change.counts()) or 1
    return scopes.most_common(1)[0][0] if scopes else ""


class Assistant:
    def __init__(self, repo_root: Path):
        self.repo_root = repo_root
        self.dg_dir = repo_root / DEEP_DIR

    def commit_message(self) -> Optional[Suggestion]:
        """A message for the staged changes; None if nothing is staged."""
        changes = index_changes(self.repo_root)
        if not changes:
            return None
        kind, scope = change_type(changes), _scope(changes)
        added = [s for c in changes for s in _symbol_changes(c)[0] if "." not in s]
        verb = "add" if all(c.old is None for c in changes) else \
            "remove" if all(c.new is None for c in changes) else "update"
        if len(changes) == 1 and added and changes[0].old is not None:
            subject = "add " + ", ".join(added[:3])
        elif len(changes) <= 2:
            subject = f"{verb} " + " and ".join(PurePosixPath(c.path).name for c in changes)
        else:
            subject = f"{verb} {len(changes)} files"
        body, notes = [], []
        for change in changes[:20]:
            plus, minus = change.counts()
            new, gone = _symbol_changes(change)
            parts = [f"+{plus} -{minus}"] if not change.binary else ["binary"]
            parts += [f"adds {', '.join(new[:5])}"] if new else []
            parts += [f"removes {', '.join(gone[:5])}"] if gone else []
            body.append(f"- {change.path}: {'; '.join(parts)}")
            public = [name for name in gone if not any(p.startswith("_") for p in name.split("."))]
            if public and _area(change.path) == "code":
                notes.append(f"{change.path} no longer has {', '.join(public[:5])}: if others use it, "
                             f"mark the commit as breaking ('{kind}!:').")
        if len(changes) > 20:
            body.append(f"- and {len(changes) - 20} more files")
        title = f"{kind}({scope}): {subject}" if scope and kind not in ("docs", "test") else f"{kind}: {subject}"
        return Suggestion(title + ("\n\n" + "\n".join(body) if len(changes) > 1 else ""), notes)

    def review(self) -> Suggestion:
        """Things in the staged changes that usually do not belong in a commit."""
        changes, found = index_changes(self.repo_root), []
        for change in changes:
            if change.new is None:
                continue
            if len(change.new.data) > LARGE_FILE:
                found.append(f"{change.path}: large file ({len(change.new.data) / 1048576:.0f} MB)")
            if change.path.endswith(".py") and _symbols(change.new.data) is None:
                found.append(f"{change.path}: Python syntax error")
            for number, line in _added_lines(change):
                if any(pattern.search(line) for pattern in _SECRETS):
                    found.append(f"{change.path}:{number}: looks like a secret")
                found += [f"{change.path}:{number}: {what}" for pattern, what in _LEFTOVERS if pattern.search(line)]
        if not changes:
            return Suggestion("Nothing is staged.")
        return Suggestion(f"{len(found)} finding(s) in {len(changes)} staged file(s)" if found
                          else f"No findings in {len(changes)} staged file(s)", found)

    def branch_name(self, description: str = "") -> Suggestion:
        """A branch name from a description, or from the staged changes."""
        kind = "feat"
        if not description:
            changes = index_changes(self.repo_root)
            if not changes:
                return Suggestion("Nothing is staged; describe the work with --description.")
            kind = change_type(changes)
            description = " ".join(dict.fromkeys(PurePosixPath(c.path).stem for c in changes[:3]))
        elif _FIX_WORDS.search(description):
            kind = "fix"
        words = re.findall(r"[a-z0-9]+", description.lower().replace("_", " "))[:6]
        return Suggestion(f"{kind}/{'-'.join(words) or 'work'}")

    def predict_merge(self, source: str, target: str) -> Suggestion:
        """Run the merge in memory and report the conflicts it would have."""
        from deep.core.merge import merge_commits
        ours, theirs = resolve_commit(self.dg_dir, target), resolve_commit(self.dg_dir, source)
        conflicts = merge_commits(self.dg_dir / "objects", ours, theirs).conflicts
        dirty = [] if not read_index(self.dg_dir).conflicts() else ["The index has unresolved conflicts right now."]
        if not conflicts:
            return Suggestion(f"'{source}' merges into '{target}' without conflicts", dirty)
        return Suggestion(f"Merging '{source}' into '{target}' conflicts in {len(conflicts)} file(s)",
                          [f"{c.path} ({c.kind})" for c in conflicts] + dirty)
