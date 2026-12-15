"""
deep.storage.recovery
~~~~~~~~~~~~~~~~~~~~~

Cleans up after a process that died: puts the index back to its state before
the interrupted transaction and deletes temporary files.
"""

from __future__ import annotations

import logging
import os
import re
import time
from pathlib import Path

from deep.core.locks import BaseLock, _is_process_alive

logger = logging.getLogger("deep.storage.recovery")


def recover_stale_index_backups(dg_dir: Path) -> None:
    """Undo index changes of dead processes and remove their leftovers.

    A backup that cannot be restored right now is kept for the next attempt:
    it may be the only good copy of the index. The backup of a transaction that
    was committed is out of date and is deleted.
    """
    from deep.storage.txlog import TransactionLog

    index_path = dg_dir / "index"
    backups = sorted(dg_dir.glob("index.backup_tx_*"))
    committed = {r.tx_id for r in TransactionLog(dg_dir).read_all() if r.status == "COMMIT"} if backups else set()
    for backup in backups:
        match = re.search(r"backup_tx_(\d+)_(\d+)", backup.name)
        if not match or _is_process_alive(int(match.group(2)), since=int(match.group(1)) + 1):
            continue
        tx_id = re.sub(r"^index\.backup_tx_\d+_\d+_?|\.new$", "", backup.name)
        try:
            if tx_id in committed:
                backup.unlink()
            elif backup.name.endswith(".new"):  # there was no index before
                if index_path.exists():
                    _retry(index_path.unlink)
                backup.unlink()
            else:
                _retry(lambda: os.replace(backup, index_path))
        except FileNotFoundError:
            continue  # another process recovered it first
        except OSError as e:
            logger.warning("Cannot restore index backup %s: %s", backup.name, e)

    for path in [*dg_dir.glob(".tmp_deep_*"), *dg_dir.glob("tmp/.tmp_deep_*")]:
        match = re.match(r"\.tmp_deep_(\d+)_", path.name)
        try:
            if match and not _is_process_alive(int(match.group(1)), since=path.stat().st_mtime):
                path.unlink()
        except OSError:
            continue

    for path in dg_dir.glob("*.lock"):
        if path.name == "repo.lock" or path.name == "index.lock":
            continue  # broken by their next owner, under its guard
        lock = BaseLock(path)
        meta = lock._get_lock_meta()
        if meta and isinstance(meta.get("pid"), int) and not _is_process_alive(
                meta["pid"], since=meta.get("timestamp")):
            lock._break_stale(meta)


def _retry(action) -> None:
    for attempt in range(10):
        try:
            action()
            return
        except PermissionError:
            if attempt == 9:
                raise
            time.sleep(0.01 * (attempt + 1))
