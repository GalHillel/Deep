"""Tests for CI/CD pipelines (Phase 42)."""
from pathlib import Path
import subprocess, sys, os, json
import pytest

from deep.core.repository import DEEP_DIR
from deep.core.pipeline import PipelineRunner


@pytest.fixture
def pipeline_repo(tmp_path):
    env = os.environ.copy()
    env["PYTHONPATH"] = str(Path.cwd() / "src")
    subprocess.run([sys.executable, "-m", "deep.cli.main", "init"], cwd=tmp_path, env=env, check=True)
    
    # Create an initial commit
    (tmp_path / "a.txt").write_text("hello")
    subprocess.run([sys.executable, "-m", "deep.cli.main", "add", "a.txt"], cwd=tmp_path, env=env, check=True)
    subprocess.run([sys.executable, "-m", "deep.cli.main", "commit", "-m", "initial"], cwd=tmp_path, env=env, check=True)
    
    # Create pipeline config
    config = [
        {"name": "test-success", "command": "echo 'success'"},
        {"name": "test-fail", "command": "exit 1"}
    ]
    (tmp_path / DEEP_DIR / "pipeline.json").write_text(json.dumps(config))
    
    return tmp_path, env


def test_pipeline_creation(pipeline_repo):
    repo, env = pipeline_repo
    runner = PipelineRunner(repo / DEEP_DIR)
    
    from deep.core.refs import resolve_head
    sha = resolve_head(repo / DEEP_DIR)
    
    run = runner.create_run(sha)
    assert run.commit_sha == sha
    assert len(run.jobs) == 2
    assert run.jobs[0].name == "test-success"


def test_pipeline_execution(pipeline_repo):
    repo, env = pipeline_repo
    runner = PipelineRunner(repo / DEEP_DIR)
    
    from deep.core.refs import resolve_head
    sha = resolve_head(repo / DEEP_DIR)
    
    run = runner.create_run(sha)
    runner.run_pipeline(run, env=env)
    
    assert run.status == "failed"  # Because one job fails
    assert run.jobs[0].status == "success"
    assert run.jobs[1].status == "failed"


def test_pipeline_cli_list(pipeline_repo):
    repo, env = pipeline_repo
    # Trigger a run via CLI
    run = subprocess.run([sys.executable, "-m", "deep.cli.main", "pipeline", "run"], cwd=repo, env=env)
    assert run.returncode == 1  # one of the jobs fails
    
    result = subprocess.run(
        [sys.executable, "-m", "deep.cli.main", "pipeline", "list"],
        cwd=repo, env=env, capture_output=True, text=True, encoding="utf-8", check=True
    )
    assert "run_" in result.stdout


def test_pipeline_cli_status(pipeline_repo):
    repo, env = pipeline_repo
    # Trigger a run
    run = subprocess.run([sys.executable, "-m", "deep.cli.main", "pipeline", "run"], cwd=repo, env=env)
    assert run.returncode == 1  # one of the jobs fails
    
    # Get run ID from list
    list_res = subprocess.run(
        [sys.executable, "-m", "deep.cli.main", "pipeline", "list"],
        cwd=repo, env=env, capture_output=True, text=True, encoding="utf-8", check=True
    )
    run_id = None
    for line in list_res.stdout.splitlines():
        if line.startswith("run_"):
            run_id = line.split()[0]
            break
    assert run_id is not None
    
    # Check status
    status_res = subprocess.run(
        [sys.executable, "-m", "deep.cli.main", "pipeline", "status", run_id],
        cwd=repo, env=env, capture_output=True, text=True, encoding="utf-8", check=True
    )
    assert run_id in status_res.stdout
    assert "test-success" in status_res.stdout
    assert "test-fail" in status_res.stdout
