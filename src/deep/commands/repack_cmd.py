"""
deep.commands.repack_cmd
~~~~~~~~~~~~~~~~~~~~~~~~
``deep repack`` command implementation.
"""

from __future__ import annotations

import sys

from deep.core.constants import DEEP_DIR
from deep.core.errors import DeepCLIException
from deep.core.gc import repack
from deep.core.repository import find_repo
from deep.storage.transaction import TransactionManager


def run(args) -> None:
    """Execute the ``repack`` command."""
    try:
        repo_root = find_repo()
    except FileNotFoundError as exc:
        print(f"Deep: error: {exc}", file=sys.stderr)
        raise DeepCLIException(1)
    dg_dir = repo_root / DEEP_DIR
    with TransactionManager(dg_dir) as tx:
        tx.begin("repack")
        result = repack(dg_dir)
        tx.commit()
    if result.pack_id:
        size = (dg_dir / "objects" / "pack" / f"pack-{result.pack_id}.pack").stat().st_size
        print(f"Packed {result.packed} objects into pack-{result.pack_id}.pack ({size / 1024:.1f} KiB).")
    elif result.packed:
        print(f"Already packed ({result.packed} objects).")
    else:
        print("Nothing to repack (no objects in use).")
