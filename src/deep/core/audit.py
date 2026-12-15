"""
deep.core.audit
~~~~~~~~~~~~~~~

A log of repository operations in ``.deep/audit.log``, one JSON object a line.

Each entry contains a SHA-256 hash over its data and the previous entry's
hash, so changing, removing or inserting an entry breaks the chain from there
on. The chain has no secret: someone who can write the file can also rebuild
all of it. It reveals accidents and partial edits, not a careful attacker.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import os
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import List, Optional, Tuple

from deep.core.locks import BaseLock
from deep.utils.utils import AtomicWriter


@dataclass
class AuditEntry:
    timestamp: float
    user: str
    action: str
    ref: str = ""
    sha: str = ""
    client: str = "local"
    details: str = ""
    entry_hash: str = ""
    prev_hash: str = ""

    def compute_hash(self) -> str:
        data = asdict(self)
        del data["entry_hash"], data["prev_hash"]
        return hashlib.sha256(f"{self.prev_hash}|{json.dumps(data, sort_keys=True)}".encode("utf-8")).hexdigest()


def _parse(line: str) -> Optional[AuditEntry]:
    try:
        return AuditEntry(**json.loads(line))
    except (ValueError, TypeError):
        return None


class AuditLog:
    """Append-only, hash-chained operation log."""

    def __init__(self, dg_dir: Path):
        self.log_path = dg_dir / "audit.log"

    def _lines(self) -> List[str]:
        try:
            return [line for line in self.log_path.read_text(encoding="utf-8").split("\n") if line.strip()]
        except FileNotFoundError:
            return []

    def _tail(self) -> Tuple[str, bool]:
        """Hash of the last entry, and whether the file ends in mid-line."""
        try:
            with open(self.log_path, "rb") as f:
                f.seek(0, os.SEEK_END)
                f.seek(max(0, f.tell() - 65536))
                data = f.read()
        except FileNotFoundError:
            return "", False
        for line in reversed(data.decode("utf-8", "replace").split("\n")):
            entry = _parse(line) if line.strip() else None
            if entry:
                return entry.entry_hash, not data.endswith(b"\n")
        return "", bool(data) and not data.endswith(b"\n")

    def record(self, user: str, action: str, ref: str = "", sha: str = "", client: str = "local",
               details: str = "") -> None:
        # One writer at a time, or two entries would follow the same predecessor.
        with BaseLock(self.log_path.with_name("audit.chain.lock"), timeout=10.0):
            previous, torn = self._tail()
            entry = AuditEntry(time.time(), user, action, ref, sha, client, details, prev_hash=previous)
            entry.entry_hash = entry.compute_hash()
            with AtomicWriter(self.log_path, mode="a") as aw:
                aw.write(("\n" if torn else "") + json.dumps(asdict(entry)) + "\n")

    def read_all(self) -> List[AuditEntry]:
        return [entry for entry in map(_parse, self._lines()) if entry]

    def read_by_user(self, user: str) -> List[AuditEntry]:
        return [e for e in self.read_all() if e.user == user]

    def read_by_action(self, action: str) -> List[AuditEntry]:
        return [e for e in self.read_all() if e.action == action]

    def verify_chain(self) -> Tuple[bool, int]:
        """``(True, -1)``, or ``(False, index of the first bad line)``."""
        previous = ""
        for i, line in enumerate(self._lines()):
            entry = _parse(line)
            if entry is None:
                return False, i
            if not entry.entry_hash and not previous:
                continue  # written before the log had hashes
            if entry.prev_hash != previous or entry.compute_hash() != entry.entry_hash:
                return False, i
            previous = entry.entry_hash
        return True, -1

    def export_report(self) -> str:
        """The whole log as a table, with the state of the chain."""
        entries = self.read_all()
        valid, position = self.verify_chain()
        state = "✅ valid" if valid else f"❌ BROKEN at entry {position}"
        lines = ["DEEP AUDIT REPORT", f"Entries: {len(entries)}", f"Hash chain: {state}", "",
                 f"{'#':<5} {'TIME':<20} {'USER':<15} {'ACTION':<15} {'HASH':<12}", "-" * 70]
        for i, e in enumerate(entries):
            when = datetime.datetime.fromtimestamp(e.timestamp).strftime("%Y-%m-%d %H:%M:%S")
            lines.append(f"{i:<5} {when:<20} {e.user:<15} {e.action:<15} {e.entry_hash[:10] or 'n/a'}")
        return "\n".join(lines)
