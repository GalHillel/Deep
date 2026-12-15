"""
deep.commands.blame_cmd
~~~~~~~~~~~~~~~~~~~~~~~
``deep blame <file> [<commit>]``: the commit that last changed each line.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from deep.core.blame import file_at, get_blame
from deep.core.constants import DEEP_DIR
from deep.core.errors import DeepCLIException
from deep.core.linediff import split_lines
from deep.core.refs import resolve_commit
from deep.core.repository import find_repo
from deep.storage.objects import read_object
from deep.utils.utils import format_date


def run(args) -> None:
    """Execute the ``blame`` command."""
    try:
        repo_root = find_repo()
        path = Path(os.path.abspath(args.file)).relative_to(repo_root).as_posix()
    except FileNotFoundError as exc:
        print(f"Deep: error: {exc}", file=sys.stderr)
        raise DeepCLIException(1)
    except ValueError:
        print(f"Deep: error: {args.file} is outside the repository.", file=sys.stderr)
        raise DeepCLIException(1)

    dg_dir = repo_root / DEEP_DIR
    sha = resolve_commit(dg_dir, args.commit)
    data = file_at(dg_dir / "objects", read_object(dg_dir / "objects", sha), path)
    if data is None:
        print(f"Deep: error: no file '{path}' in {args.commit}.", file=sys.stderr)
        raise DeepCLIException(1)
    if b"\0" in data[:8000]:
        print(f"Deep: error: '{path}' is a binary file.", file=sys.stderr)
        raise DeepCLIException(1)

    lines = split_lines(data)
    hunks = get_blame(dg_dir, path, sha)
    authors = {h.commit_sha: h.author.split(" <")[0][:20] for h in hunks}
    author_width = max((len(a) for a in authors.values()), default=0)
    number_width = len(str(len(lines)))
    for hunk in hunks:
        commit = read_object(dg_dir / "objects", hunk.commit_sha)
        when = format_date(commit.timestamp, commit.timezone)
        for number in range(hunk.start_line, hunk.start_line + hunk.num_lines):
            text = lines[number - 1].decode("utf-8", "replace").rstrip("\r\n")
            print(f"{hunk.commit_sha[:8]} ({authors[hunk.commit_sha]:<{author_width}} {when} "
                  f"{number:>{number_width}}) {text}")
