"""Shared fixtures: isolation from the developer's own environment."""

import os
import sys

import pytest

_SLOW = ("test_chaos", "test_crash", "test_resilience", "test_stress", "test_large", "test_massive")


def pytest_collection_modifyitems(items):
    """Mark tests by location, so that CI can split them."""
    here = os.path.dirname(__file__)
    for item in items:
        rel = os.path.relpath(str(item.fspath), start=here).replace("\\", "/")
        if rel.startswith("performance/"):
            item.add_marker(pytest.mark.bench)
            item.add_marker(pytest.mark.slow)
        if os.path.basename(rel).startswith(_SLOW):
            item.add_marker(pytest.mark.slow)
        if rel.startswith(("network/", "interop/")):
            item.add_marker(pytest.mark.network)


@pytest.fixture(autouse=True)
def no_global_config_left(isolated_environment):
    """A login or identity that one test stores must not reach the next."""
    yield
    (isolated_environment / ".deepconfig").unlink(missing_ok=True)


@pytest.fixture(autouse=True, scope="session")
def isolated_environment(tmp_path_factory):
    """No tokens, no global configuration, and a home directory of our own."""
    home = tmp_path_factory.mktemp("home")
    patch = pytest.MonkeyPatch()
    for name in ("DEEP_TOKEN", "DEEP_TOKEN_HOST", "GH_TOKEN", "GITHUB_TOKEN", "GL_TOKEN", "GITLAB_TOKEN",
                 "DEEP_DAEMON_TOKEN", "DEEP_PASSPHRASE", "DEEP_DEBUG", "DEEP_CRASH_TEST"):
        patch.delenv(name, raising=False)
    for name, value in {
        "HOME": str(home), "USERPROFILE": str(home),
        "APPDATA": str(home / "AppData" / "Roaming"), "LOCALAPPDATA": str(home / "AppData" / "Local"),
        "GIT_AUTHOR_NAME": "Deep User", "GIT_AUTHOR_EMAIL": "user@example.com",
        "GIT_COMMITTER_NAME": "Deep User", "GIT_COMMITTER_EMAIL": "user@example.com",
        "GIT_CONFIG_NOSYSTEM": "1", "PYTHONUTF8": "1",
        # ``deep`` is the one under test, also when its environment is not activated.
        "PATH": os.path.dirname(sys.executable) + os.pathsep + os.environ.get("PATH", ""),
    }.items():
        patch.setenv(name, value)
    yield home
    patch.undo()


@pytest.fixture(autouse=True)
def clean_process_state():
    """Undo what running the CLI inside the test process leaves behind."""
    cwd = os.getcwd()
    yield
    from deep.core import runtime_guard
    from deep.utils.logger import shutdown_logging
    runtime_guard._active = False  # only tests do this: they run git to compare
    shutdown_logging()  # open log files cannot be deleted on Windows
    os.chdir(cwd)


@pytest.fixture
def tmp_repo(tmp_path):
    """
    Global fixture for storage tests that enforces:
    1. Real filesystem usage (via tmp_path)
    2. No file leaks (*.lock, *.tmp, *.journal, *.partial, .tmp_deep_*)
    3. Proper cleanup of .corrupt files unless explicitly allowed.
    """
    from deep.core.repository import DEEP_DIR
    dg_dir = tmp_path / DEEP_DIR
    dg_dir.mkdir()
    
    yield dg_dir
    
    # Post-test leak detection
    leaks = []
    # Check for common leak patterns
    patterns = ["*.lock", "*.tmp", "*.journal", "*.partial", ".tmp_deep_*"]
    for pattern in patterns:
        leaks.extend(list(dg_dir.glob(pattern)))
        
    # Check for .corrupt files
    corrupt_files = list(dg_dir.glob("index.corrupt.*"))
    if corrupt_files:
        # If the test passed, it should have cleaned up its own .corrupt files
        # unless it was specifically testing corruption RECOVERY and left them.
        # But per user rules: "If test intentionally creates .corrupt file: it must clean it up itself."
        leaks.extend(corrupt_files)
        
    if leaks:
        raise RuntimeError(f"STORAGE LEAK DETECTED: Files left in repository: {[f.name for f in leaks]}")
