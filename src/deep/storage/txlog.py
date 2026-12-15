"""
deep.storage.txlog
~~~~~~~~~~~~~~~~~~

Write-ahead log of repository operations (``.deep/txlog``, one JSON record
per line).

A ``BEGIN`` record says what an operation is about to change. ``COMMIT`` or
``ROLLBACK`` closes it. A transaction without either was interrupted, and
:meth:`TransactionLog.recover` finishes or undoes it. The log also serves
``deep rollback`` and keeps recently replaced commits safe from ``gc``.
"""

from __future__ import annotations

import json
import time
import uuid
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Optional

from deep.utils.utils import AtomicWriter, DeepError

MAX_LOG_BYTES = 1024 * 1024
KEEP_RECORDS = 1000

#: Operations that also rewrite tracked files.
CHANGES_WORKTREE = frozenset({"checkout", "reset-hard", "merge", "merge-ff", "merge-3way",
                              "rebase", "pull", "rollback", "cherry-pick", "revert"})
RECOVERABLE = CHANGES_WORKTREE | {"commit", "reset-soft", "reset-mixed"}


@dataclass
class TxRecord:
    tx_id: str
    operation: str  # "commit", "push", "merge", etc.
    status: str     # "BEGIN", "COMMIT", "ROLLBACK"
    timestamp: float
    details: str = ""
    target_object_id: str = ""
    branch_ref: str = ""
    previous_commit_sha: str = ""
    signature: str = ""       # HMAC of the record, if signing was requested
    signing_key_id: str = ""
    head_value: str = ""      # new raw HEAD, for checkouts


class TransactionLog:
    """Write-ahead log at .deep/txlog.

    Supports signed WAL entries for tamper detection during recovery.
    """

    def __init__(self, dg_dir: Path):
        self.log_path = dg_dir / "txlog"
        self.dg_dir = dg_dir

    def begin(self, operation: str, details: str = "", target_object_id: str = "",
              branch_ref: str = "", previous_commit_sha: str = "",
              signing_key_id: Optional[str] = None, head_value: str = "",
              tx_id: str = "") -> str:
        """Start a new transaction, return tx_id.

        If signing_key_id is provided, the WAL entry is signed.
        """
        tx_id = tx_id or self.new_id(operation)
        record = TxRecord(
            tx_id=tx_id,
            operation=operation,
            status="BEGIN",
            timestamp=time.time(),
            details=details,
            target_object_id=target_object_id,
            branch_ref=branch_ref,
            previous_commit_sha=previous_commit_sha,
            head_value=head_value,
        )

        if signing_key_id:
            record = self._sign_record(record, signing_key_id)

        self._write(record)
        return tx_id

    @staticmethod
    def new_id(operation: str) -> str:
        """A unique transaction ID."""
        return f"{operation}_{int(time.time() * 1000)}_{uuid.uuid4().hex[:8]}"

    def commit(self, tx_id: str):
        """Mark a transaction as committed."""
        self._write(TxRecord(
            tx_id=tx_id, 
            operation="", 
            status="COMMIT", 
            timestamp=time.time()
        ))

    def rollback(self, tx_id: str, reason: str = ""):
        """Mark a transaction as rolled back."""
        self._write(TxRecord(tx_id=tx_id, operation="", status="ROLLBACK",
                             timestamp=time.time(), details=reason))

    def _sign_record(self, record: TxRecord, key_id: str) -> TxRecord:
        """Sign a WAL record using the specified key."""
        try:
            from deep.core.security import KeyManager, CommitSigner
            km = KeyManager(self.dg_dir)
            signer = CommitSigner(km)
            data = json.dumps(asdict(record), sort_keys=True).encode("utf-8")
            sig_hex, used_key_id = signer.sign(data, key_id)
            record.signature = sig_hex
            record.signing_key_id = used_key_id
        except Exception:
            pass  # Signing is optional; failure doesn't block operation
        return record

    def _lock(self):
        from deep.core.locks import BaseLock
        return BaseLock(self.log_path.with_suffix(".lock"), timeout=10.0)

    def _write(self, record: TxRecord):
        """Append one record durably, dropping old history when it grows."""
        with self._lock():
            try:
                too_big = record.status != "BEGIN" and self.log_path.stat().st_size > MAX_LOG_BYTES
            except OSError:
                too_big = False
            torn = self._ends_mid_line()
            with AtomicWriter(self.log_path, mode="a") as f:
                f.write(("\n" if torn else "") + json.dumps(asdict(record)) + "\n")
            if too_big:
                self._compact()

    def _ends_mid_line(self) -> bool:
        """Whether a crash cut off the last record."""
        try:
            with open(self.log_path, "rb") as f:
                f.seek(-1, 2)
                return f.read(1) != b"\n"
        except OSError:
            return False  # missing or empty

    def _compact(self):
        """Keep the newest records and every unfinished transaction."""
        records = self._parse()
        keep = {r.tx_id for r in records[-KEEP_RECORDS:]}
        keep |= {r.tx_id for r in self._incomplete(records)}
        with AtomicWriter(self.log_path, mode="w") as f:
            for r in records:
                if r.tx_id in keep:
                    f.write(json.dumps(asdict(r)) + "\n")

    def _parse(self) -> list[TxRecord]:
        try:
            text = self.log_path.read_text(encoding="utf-8", errors="replace")
        except FileNotFoundError:
            return []
        records = []
        for line in text.splitlines():
            try:
                records.append(TxRecord(**json.loads(line)))
            except (ValueError, TypeError):
                continue  # blank, or torn by a crash while appending
        return records

    def read_all(self) -> list[TxRecord]:
        """All records, oldest first."""
        if not self.log_path.exists():
            return []
        with self._lock():
            return self._parse()

    @staticmethod
    def _incomplete(records: list[TxRecord]) -> list[TxRecord]:
        finished = {r.tx_id for r in records if r.status in ("COMMIT", "ROLLBACK")}
        return [r for r in records if r.status == "BEGIN" and r.tx_id not in finished]

    def get_incomplete(self) -> list[TxRecord]:
        """Transactions that began but neither committed nor rolled back."""
        return self._incomplete(self.read_all())

    def needs_recovery(self) -> bool:
        """Whether a transaction was interrupted (or is running right now)."""
        return bool(self.get_incomplete())

    def verify_record_signature(self, record: TxRecord) -> bool:
        """Verify the HMAC signature of a WAL record.

        Returns True if valid or if unsigned (backward compat).
        """
        if not record.signature or not record.signing_key_id:
            return True  # Unsigned records pass (backward compat)

        try:
            from deep.core.security import KeyManager, CommitSigner
            km = KeyManager(self.dg_dir)
            signer = CommitSigner(km)

            # Reconstruct the record without signature for verification
            verify_record = TxRecord(
                tx_id=record.tx_id,
                operation=record.operation,
                status=record.status,
                timestamp=record.timestamp,
                details=record.details,
                target_object_id=record.target_object_id,
                branch_ref=record.branch_ref,
                previous_commit_sha=record.previous_commit_sha,
                head_value=record.head_value,
            )
            data = json.dumps(asdict(verify_record), sort_keys=True).encode("utf-8")
            return signer.verify(data, record.signature, record.signing_key_id)
        except Exception:
            return False

    def verify_all(self) -> list[tuple[str, bool]]:
        """Verify signatures on all WAL records.

        Returns list of (tx_id, is_valid) tuples.
        """
        results = []
        for record in self.read_all():
            is_valid = self.verify_record_signature(record)
            results.append((record.tx_id, is_valid))
        return results

    def recover(self, timeout: float = 5.0) -> int:
        """Finish or undo transactions of processes that died.

        Holds the repository lock, so a transaction that is still running in
        another process is never touched. Repeating it is harmless. Returns
        how many transactions were resolved.

        Raises:
            TimeoutError: Another process is working in the repository.
        """
        if not self.get_incomplete():
            return 0
        from deep.core.locks import RepositoryLock
        with RepositoryLock(self.dg_dir, timeout=timeout):
            incomplete = self.get_incomplete()
            for record in incomplete:
                if not self.verify_record_signature(record):
                    self.rollback(record.tx_id, "Crash recovery: WAL signature verification failed")
                    continue
                try:
                    self._recover_one(record)
                except (OSError, ValueError, DeepError) as e:
                    self.rollback(record.tx_id, f"Crash recovery: {e}")
            return len(incomplete)

    def _recover_one(self, record: TxRecord) -> None:
        """Roll one transaction forward if its result is complete, else back.

        Objects are written before the transaction begins, so a transaction
        whose target commit exists only lacks file and reference updates.
        """
        from deep.core.refs import get_branch, resolve_head, update_branch, update_head
        from deep.storage import odb

        target, previous = record.target_object_id, record.previous_commit_sha
        if record.operation not in RECOVERABLE or not record.branch_ref or not target:
            self.rollback(record.tx_id, f"Crash recovery: operation '{record.operation}' aborted")
            return
        try:
            complete = odb.read_raw(self.dg_dir / "objects", target)[0] == "commit"
        except (FileNotFoundError, ValueError):
            complete = False

        branch = None
        if record.branch_ref == "HEAD":
            current = resolve_head(self.dg_dir)
        else:
            branch = record.branch_ref
            if branch.startswith("refs/heads/"):
                branch = branch[len("refs/heads/"):]
            current = get_branch(self.dg_dir, branch)

        if current != target:
            if not complete or (current or "") not in (previous, ""):
                # The target is unusable, or the branch has moved on since.
                self.rollback(record.tx_id, "Crash recovery: reference left at its current commit")
                return
        if complete and record.operation in CHANGES_WORKTREE:
            self._finish_worktree(previous, target)
        if branch is not None:
            if current != target:
                update_branch(self.dg_dir, branch, target)
        elif record.head_value or current != target:
            update_head(self.dg_dir, record.head_value or target)
        self.commit(record.tx_id)

    def _finish_worktree(self, previous: str, target: str) -> None:
        from deep.core.worktree import commit_files, finish_interrupted_switch
        from deep.storage.index import write_index

        objects_dir = self.dg_dir / "objects"
        try:
            old = commit_files(objects_dir, previous)
        except (FileNotFoundError, ValueError):
            old = {}
        index = finish_interrupted_switch(self.dg_dir.parent, old, commit_files(objects_dir, target))
        write_index(self.dg_dir, index)
