"""
deep.commands.doctor_cmd
~~~~~~~~~~~~~~~~~~~~~~~~
``deep doctor``: health check for objects, refs, index, pull requests and
issues. ``--fix`` quarantines damaged and unused objects.
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import List

from deep.core.constants import DEEP_DIR
from deep.core.errors import DeepCLIException
from deep.core.gc import quarantine
from deep.core.integrity import IntegrityReport, check_repository
from deep.core.issue import IssueManager
from deep.core.pr import PRManager
from deep.core.refs import list_branches
from deep.core.repository import find_repo
from deep.storage.transaction import TransactionManager
from deep.utils.ux import Color


def _print_errors(report: IntegrityReport) -> None:
    for sha, reason in sorted(report.corrupt.items()):
        print(Color.wrap(Color.RED, f"Error: Object {sha} is corrupt: {reason}"))
    for sha, source in sorted(report.missing.items()):
        print(Color.wrap(Color.RED, f"Error: Object {sha} is missing (needed by {source[:7]})"))
    for problem in report.broken_refs:
        print(Color.wrap(Color.RED, f"Error: {problem}"))


def _platform_warnings(dg_dir: Path) -> List[str]:
    """Pull requests and issues that refer to something that is gone."""
    warnings = []
    branches = set(list_branches(dg_dir))
    prs, issues = PRManager(dg_dir), IssueManager(dg_dir)
    for pr in prs.list_prs():
        if pr.status == "open":
            for role, name in (("head", pr.head), ("base", pr.base)):
                if name not in branches:
                    warnings.append(f"PR #{pr.id} {role} branch '{name}' missing")
        if pr.linked_issue and not issues.get_issue(pr.linked_issue):
            warnings.append(f"PR #{pr.id} linked to missing Issue #{pr.linked_issue}")
    for issue in issues.list_issues():
        warnings += [f"Issue #{issue.id} linked to missing PR #{pr_id}"
                     for pr_id in issue.linked_prs if not prs.get_pr(pr_id)]
    return warnings


def run(args) -> None:
    """Execute the ``doctor`` command; exits with 1 if errors remain."""
    try:
        repo_root = find_repo()
    except FileNotFoundError as exc:
        print(f"Deep: error: {exc}", file=sys.stderr)
        raise DeepCLIException(1)
    dg_dir = repo_root / DEEP_DIR

    print("Checking objects, references and index...")
    report = check_repository(dg_dir)
    print(f"Verified {report.checked} objects.")
    _print_errors(report)
    warnings = _platform_warnings(dg_dir)
    if report.unborn:
        warnings.append("HEAD is unborn (no commits yet)")
    for warning in warnings:
        print(Color.wrap(Color.YELLOW, f"Warning: {warning}"))
    if report.dangling:
        print(Color.wrap(Color.YELLOW, f"Warning: {len(report.dangling)} dangling objects found."))

    if getattr(args, "fix", False) and (report.corrupt or report.dangling):
        print(Color.wrap(Color.CYAN, "\nApplying fixes..."))
        with TransactionManager(dg_dir) as tx:
            tx.begin("doctor-fix")
            for sha in quarantine(dg_dir, report.corrupt, suffix="_corrupt"):
                print(Color.wrap(Color.GREEN, f"Fixed: Quarantined corrupt object {sha}"))
            for sha in quarantine(dg_dir, report.dangling):
                print(Color.wrap(Color.GREEN, f"Fixed: Quarantined dangling object {sha}"))
            tx.commit()
        # Moving a damaged object away does not bring its content back.
        report = check_repository(dg_dir)
        if not report.healthy:
            print("\nStill broken after the fixes:")
            _print_errors(report)
            print("Fetch the lost objects from a remote ('deep fetch'), or restore .deep from a backup.")

    errors = len(report.corrupt) + len(report.missing) + len(report.broken_refs)
    count = len(warnings) + len(report.dangling)
    print()
    if errors:
        print(Color.wrap(Color.RED, f"Integrity compromised. {errors} errors, {count} warnings."))
        raise DeepCLIException(1)
    if count:
        print(Color.wrap(Color.YELLOW, f"Repository consistent, but {count} warnings found."))
    else:
        print(Color.wrap(Color.GREEN, "Repository consistent and healthy."))
