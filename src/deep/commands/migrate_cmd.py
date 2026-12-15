"""
deep.commands.migrate_cmd
~~~~~~~~~~~~~~~~~~~~~~~~~
Deep ``migrate`` command: bring a repository made by an old Deep version to
the current storage format. (To import a Git repository, use ``deep clone``.)
"""

from __future__ import annotations

import sys

from deep.core.config import Config
from deep.core.constants import DEEP_DIR
from deep.core.errors import DeepCLIException
from deep.core.gc import repack
from deep.core.repository import find_repo
from deep.storage.commit_graph import build_history_graph
from deep.storage.index import read_index, write_index
from deep.storage.transaction import TransactionManager

FORMAT_VERSION = 2


def run(args) -> None:
    """Execute the ``migrate`` command."""
    try:
        repo_root = find_repo()
    except FileNotFoundError as exc:
        print(f"Deep: error: {exc}", file=sys.stderr)
        raise DeepCLIException(1)
    dg_dir = repo_root / DEEP_DIR
    config = Config(repo_root)
    version = int(config.get("core.format_version") or 1)
    if version >= FORMAT_VERSION:
        print(f"Deep: the repository already uses format {version}. No migration needed.")
        return
    with TransactionManager(dg_dir) as tx:
        tx.begin("migrate")
        result = repack(dg_dir)  # fails without changes if objects are missing or damaged
        commits = build_history_graph(dg_dir)
        write_index(dg_dir, read_index(dg_dir))
        config.set_local("core.format_version", str(FORMAT_VERSION))
        tx.commit()
    print(f"Deep: migrated from format {version} to {FORMAT_VERSION}: "
          f"{result.packed} objects packed, {commits} commits indexed.")
