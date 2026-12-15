import subprocess
import pytest
import time
import socket

def run_deep_bg(repo_dir, args):
    """Run a deep command in the background."""
    return subprocess.Popen(
        ["deep"] + args,
        cwd=repo_dir,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True, encoding="utf-8"
    )

def run_deep(repo_dir, args):
    """Run a deep command and return the result."""
    result = subprocess.run(
        ["deep"] + args,
        cwd=repo_dir,
        capture_output=True,
        text=True, encoding="utf-8"
    )
    return result

@pytest.fixture
def repo(tmp_path):
    repo_dir = tmp_path / "test_repo"
    repo_dir.mkdir()
    run_deep(repo_dir, ["init"])
    return repo_dir

def test_daemon_help(repo):
    """Test deep daemon -h matches expected usage."""
    res = run_deep(repo, ["daemon", "-h"])
    assert res.returncode == 0
    assert "usage: deep daemon" in res.stdout
    assert "--port PORT" in res.stdout

def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.mark.parametrize("custom", [False, True])
def test_daemon_listens(repo, custom):
    """The daemon answers on port 9090, or on the one that was asked for."""
    port = free_port() if custom else 9090
    proc = run_deep_bg(repo, ["daemon", "--port", str(port)] if custom else ["daemon"])
    try:
        deadline = time.monotonic() + 60
        while True:
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
                    assert b"deep v1" in s.recv(100)
                break
            except OSError:
                assert proc.poll() is None and time.monotonic() < deadline
                time.sleep(0.2)
    finally:
        proc.terminate()
        proc.communicate()

def test_daemon_no_repo(tmp_path):
    """Test deep daemon fails outside of a repository."""
    res = run_deep(tmp_path, ["daemon"])
    assert res.returncode != 0
    assert "Not a Deep repository" in res.stderr
