"""
deep.core.ignore
~~~~~~~~~~~~~~~~

Decides which untracked files to leave out.

Patterns come from ``.deepignore`` and ``.gitignore``, in the root and in any
subdirectory, with Git's rules: later patterns win, ``!`` re-includes, a
trailing ``/`` matches directories only, and nothing inside an excluded
directory can be re-included. In one directory ``.deepignore`` has the last
word over ``.gitignore``.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List, NamedTuple, Optional

from deep.core.constants import DEEP_DIR

IGNORE_FILES = (".gitignore", ".deepignore")


class Rule(NamedTuple):
    negated: bool
    directories_only: bool
    regex: "re.Pattern[str]"


def parse_pattern(line: str) -> Optional[Rule]:
    """One line of an ignore file; ``None`` for blanks, comments and errors."""
    pattern = re.sub(r"(?<!\\)\s+$", "", line)
    if not pattern or pattern.startswith("#"):
        return None
    negated = pattern.startswith("!")
    if negated:
        pattern = pattern[1:]
    directories_only = pattern.endswith("/")
    pattern = pattern.rstrip("/")
    if not pattern:
        return None
    anchored = "/" in pattern
    pattern = pattern.lstrip("/")
    try:
        regex = re.compile(("" if anchored else "(?:.*/)?") + _translate(pattern) + r"\Z", re.DOTALL)
    except re.error:
        return None
    return Rule(negated, directories_only, regex)


def _translate(pattern: str) -> str:
    out = []
    i, n = 0, len(pattern)
    while i < n:
        c = pattern[i]
        if pattern.startswith("**/", i) and (i == 0 or pattern[i - 1] == "/"):
            out.append("(?:.*/)?")
            i += 3
            continue
        if pattern[i:] == "**" and (i == 0 or pattern[i - 1] == "/"):
            out.append(".+")
            break
        if c == "*":
            while i + 1 < n and pattern[i + 1] == "*":
                i += 1
            out.append("[^/]*")
        elif c == "?":
            out.append("[^/]")
        elif c == "[":
            j = i + 1
            if j < n and pattern[j] in "!^":
                j += 1
            if j < n and pattern[j] == "]":
                j += 1
            while j < n and pattern[j] != "]":
                j += 1
            if j < n:
                body = pattern[i + 1:j].replace("\\", "\\\\").replace("[", "\\[")
                if body[0] in "!^":
                    body = "^/" + body[1:]
                out.append(f"[{body}]")
                i = j
            else:
                out.append(re.escape(c))
        elif c == "\\" and i + 1 < n:
            i += 1
            out.append(re.escape(pattern[i]))
        else:
            out.append(re.escape(c))
        i += 1
    return "".join(out)


def _read_rules(path: Path) -> List[Rule]:
    try:
        raw = path.read_bytes()
    except OSError:
        return []
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):  # written by Windows PowerShell
        text = raw.decode("utf-16", "replace")
    else:
        text = raw.decode("utf-8-sig", "replace")
    return [rule for rule in map(parse_pattern, text.splitlines()) if rule]


class IgnoreEngine:
    """Matches paths against the ignore files of one working directory."""

    def __init__(self, repo_root: Path) -> None:
        self.repo_root = repo_root
        self._rules: Dict[str, List[Rule]] = {}
        self._directories: Dict[str, bool] = {"": False}

    def _rules_in(self, directory: str) -> List[Rule]:
        rules = self._rules.get(directory)
        if rules is None:
            base = self.repo_root / directory if directory else self.repo_root
            rules = [rule for name in IGNORE_FILES for rule in _read_rules(base / name)]
            self._rules[directory] = rules
        return rules

    def _matches(self, path: str, is_dir: bool) -> bool:
        """Last matching rule, the closest directory first."""
        parts = path.split("/")
        for depth in range(len(parts) - 1, -1, -1):
            rest = "/".join(parts[depth:])
            for rule in reversed(self._rules_in("/".join(parts[:depth]))):
                if (is_dir or not rule.directories_only) and rule.regex.match(rest):
                    return not rule.negated
        return False

    def _directory_ignored(self, path: str) -> bool:
        known = self._directories.get(path)
        if known is None:
            parent, _, name = path.rpartition("/")
            known = name in (DEEP_DIR, ".git") or self._directory_ignored(parent) or self._matches(path, True)
            self._directories[path] = known
        return known

    def is_ignored(self, rel_path: str, is_dir: bool = False) -> bool:
        """Whether a path relative to the repository root is ignored."""
        path = rel_path.replace("\\", "/")
        if path.endswith("/"):
            path, is_dir = path.rstrip("/"), True
        if is_dir:
            return self._directory_ignored(path)
        return self._directory_ignored(path.rpartition("/")[0]) or self._matches(path, False)
