"""
deep.commands.fsck_cmd
~~~~~~~~~~~~~~~~~~~~~~
``deep fsck``: check every object and every reference.
"""

from __future__ import annotations

import sys

from deep.core.constants import DEEP_DIR
from deep.core.errors import DeepCLIException
from deep.core.integrity import check_repository
from deep.core.repository import find_repo

_SHOWN = 5


def run(args) -> None:
    """Execute the ``fsck`` command; exits with 1 if anything is damaged."""
    try:
        repo_root = find_repo()
    except FileNotFoundError as exc:
        print(f"Deep: error: {exc}", file=sys.stderr)
        raise DeepCLIException(1)

    report = check_repository(repo_root / DEEP_DIR)
    print(f"Checked {report.checked} objects, {len(report.corrupt)} corrupt, {len(report.missing)} missing.")
    for sha, reason in sorted(report.corrupt.items()):
        print(f"  corrupt: {sha} ({reason})")
    for sha, source in sorted(report.missing.items()):
        print(f"  missing: {sha} (needed by {source})")
    for problem in report.broken_refs:
        print(f"  broken: {problem}")
    if report.dangling:
        print(f"Found {len(report.dangling)} dangling objects (not used by anything, harmless):")
        for sha in sorted(report.dangling)[:_SHOWN]:
            print(f"  dangling: {sha}")
        if len(report.dangling) > _SHOWN:
            print(f"  ... and {len(report.dangling) - _SHOWN} more.")
    if report.healthy:
        print("Fsck complete. Repository is healthy.")
        return
    print("Fsck complete. Repository has integrity ISSUES.")
    raise DeepCLIException(1)
