"""Tests for the audit log."""
from pathlib import Path
import subprocess, sys, os
import pytest

from deep.core.audit import AuditLog
from deep.core.repository import DEEP_DIR


@pytest.fixture
def enterprise_repo(tmp_path):
    env = os.environ.copy()
    env["PYTHONPATH"] = str(Path.cwd() / "src")
    subprocess.run([sys.executable, "-m", "deep.cli.main", "init"], cwd=tmp_path, env=env, check=True)
    return tmp_path


# ── Audit Log Tests ──
def test_audit_record_and_read(enterprise_repo):
    log = AuditLog(enterprise_repo / DEEP_DIR)
    log.record("alice", "commit", ref="refs/heads/main", sha="abc123")
    log.record("bob", "push", ref="refs/heads/main", sha="def456")
    entries = log.read_all()
    assert len(entries) == 2
    assert entries[0].user == "alice"
    assert entries[1].action == "push"


def test_audit_filter_by_user(enterprise_repo):
    log = AuditLog(enterprise_repo / DEEP_DIR)
    log.record("alice", "commit")
    log.record("bob", "push")
    log.record("alice", "merge")
    assert len(log.read_by_user("alice")) == 2


def test_audit_filter_by_action(enterprise_repo):
    log = AuditLog(enterprise_repo / DEEP_DIR)
    log.record("alice", "commit")
    log.record("bob", "commit")
    log.record("alice", "push")
    assert len(log.read_by_action("commit")) == 2
