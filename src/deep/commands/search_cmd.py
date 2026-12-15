"""
deep.commands.search_cmd
~~~~~~~~~~~~~~~~~~~~~~~~~~~~
``deep search`` command implementation.
"""

from __future__ import annotations
from deep.core.errors import DeepCLIException

import sys

from deep.core.constants import DEEP_DIR
from deep.core.repository import find_repo
from deep.core.search import search_history


MAX_RESULTS = 1000


def run(args) -> None:
    try:
        repo_root = find_repo()
    except FileNotFoundError as exc:
        print(f"Deep: error: {exc}", file=sys.stderr)
        raise DeepCLIException(1)

    dg_dir = repo_root / DEEP_DIR
    pattern = args.query
    
    print(f"Searching history for '{pattern}'...")
    results = search_history(dg_dir, pattern, MAX_RESULTS)
    
    if not results:
        print("No matches found.")
        return
        
    for res in results:
        print(f"{res.commit_sha[:7]}:{res.rel_path}:{res.line_num}: {res.content}")
    
    print(f"\nFound {len(results)} match(es)." + (" There may be more." if len(results) == MAX_RESULTS else ""))
