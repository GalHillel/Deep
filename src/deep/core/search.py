"""
deep.core.search
~~~~~~~~~~~~~~~~
Finds lines in every version of every file in the current branch's history.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Set, Tuple

from deep.core.errors import DeepError
from deep.core.refs import log_history
from deep.core.worktree import commit_files
from deep.storage.objects import Blob, read_object


@dataclass
class SearchResult:
    commit_sha: str  #: the oldest commit that has this version of the file
    rel_path: str
    line_num: int
    content: str


def search_history(dg_dir: Path, pattern: str, max_results: int = 100) -> List[SearchResult]:
    """Lines that match the regular expression *pattern*, newest versions first.

    Case is ignored. Every version of a file is reported once, with the commit
    that introduced it.
    """
    try:
        regex = re.compile(pattern, re.IGNORECASE)
    except re.error as exc:
        raise DeepError(f"invalid regular expression '{pattern}': {exc}")
    objects_dir = dg_dir / "objects"
    introduced: Dict[Tuple[str, str], str] = {}
    commits = log_history(dg_dir)
    for commit in commits:  # newest first, so the oldest commit stays
        for path, (_, blob) in commit_files(objects_dir, commit).items():
            introduced[path, blob] = commit
    order = {commit: i for i, commit in enumerate(commits)}

    results: List[SearchResult] = []
    matches: Dict[str, List[Tuple[int, str]]] = {}
    binary: Set[str] = set()
    for (path, blob), commit in sorted(introduced.items(), key=lambda item: (order[item[1]], item[0])):
        if blob not in matches and blob not in binary:
            obj = read_object(objects_dir, blob)
            data = obj.data if isinstance(obj, Blob) else b""
            if b"\0" in data[:8000]:
                binary.add(blob)
                continue
            lines = data.decode("utf-8", errors="replace").splitlines()
            matches[blob] = [(n, line) for n, line in enumerate(lines, 1) if regex.search(line)]
        for number, line in matches.get(blob, ()):
            if len(results) == max_results:
                return results
            results.append(SearchResult(commit, path, number, line.strip()))
    return results
