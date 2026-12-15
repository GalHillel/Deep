"""
deep.commands.verify_cmd
~~~~~~~~~~~~~~~~~~~~~~~~
``deep verify``: object hashes, history, commit signatures, the audit chain
and the write-ahead log. Exits with 2 if anything fails.
"""

from __future__ import annotations

import sys
from typing import List, Tuple

from deep.core.audit import AuditLog
from deep.core.constants import DEEP_DIR
from deep.core.errors import DeepCLIException
from deep.core.integrity import check_repository
from deep.core.repository import find_repo
from deep.core.security import CommitSigner, KeyManager
from deep.storage.txlog import TransactionLog


def run(args) -> None:
    """Execute the ``verify`` command."""
    try:
        repo_root = find_repo()
    except FileNotFoundError as exc:
        print(f"Deep: error: {exc}", file=sys.stderr)
        raise DeepCLIException(1)
    dg_dir = repo_root / DEEP_DIR
    everything = getattr(args, "all", False)
    progress = (lambda sha: print(f"  verify: {sha}")) if getattr(args, "verbose", False) else None

    print("Checking all stored objects..." if everything else "Checking objects in use...")
    report = check_repository(dg_dir, all_objects=everything, progress=progress)
    results: List[Tuple[str, bool, str]] = []

    problems = len(report.corrupt) + len(report.missing)
    results.append(("Object integrity", not problems,
                    f"{report.checked} objects, {len(report.corrupt)} corrupt, {len(report.missing)} missing"))
    results.append(("References", not report.broken_refs, "; ".join(report.broken_refs) or "all resolve"))

    signer = CommitSigner(KeyManager(dg_dir))
    signed = {sha: c for sha, c in report.commits.items() if c.signature}
    bad, unknown = [], []
    for sha, commit in signed.items():
        key_id = commit.signature.split(":")[1] if commit.signature.count(":") == 2 else ""
        if signer.key_manager.get_key(key_id) is None:
            unknown.append(sha)
        elif not signer.verify_commit(commit):
            bad.append(sha)
    text = f"{len(signed)} of {len(report.commits)} commits signed, {len(signed) - len(bad) - len(unknown)} verified"
    if unknown:
        text += f", {len(unknown)} with a key that is not in this repository"
    if bad:
        text += ", INVALID: " + ", ".join(sha[:10] for sha in bad)
    results.append(("Commit signatures", not bad, text))

    audit = AuditLog(dg_dir)
    valid, position = audit.verify_chain()
    results.append(("Audit chain", valid, f"{len(audit.read_all())} entries" if valid
                    else f"broken at entry {position}"))
    log = TransactionLog(dg_dir).verify_all()
    failed = sum(1 for _, ok in log if not ok)
    results.append(("Write-ahead log", not failed, f"{len(log)} entries, {failed} invalid"))

    print("\nVERIFICATION REPORT")
    for name, ok, text in results:
        print(f"  {'✅' if ok else '❌'} {name}: {text}")
    for sha, reason in sorted(report.corrupt.items()):
        print(f"  corrupt: {sha} ({reason})")
    for sha, source in sorted(report.missing.items()):
        print(f"  missing: {sha} (needed by {source})")
    if all(ok for _, ok, _ in results):
        print("\nOverall: ALL CHECKS PASSED")
        return
    print("\nOverall: ISSUES DETECTED")
    raise DeepCLIException(2)
