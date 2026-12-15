"""
deep.commands.maintenance_cmd
~~~~~~~~~~~~~~~~~~~~~~~~~~~~~
``deep maintenance`` command implementation.
"""

from __future__ import annotations

import sys

from deep.core.errors import DeepCLIException
from deep.core.maintenance import run_maintenance
from deep.core.repository import find_repo


def run(args) -> None:
    """Execute the ``maintenance`` command."""
    try:
        repo_root = find_repo()
    except FileNotFoundError as exc:
        print(f"Deep: error: {exc}", file=sys.stderr)
        raise DeepCLIException(1)
    if run_maintenance(repo_root, force=getattr(args, "force", False)):
        print("Deep: maintenance complete.")
    else:
        print("Deep: maintenance ran within the last day, nothing to do (use --force to run it now).")
