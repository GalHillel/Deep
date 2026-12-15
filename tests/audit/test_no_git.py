"""Deep never needs or starts Git. ``tools/git_independence`` checks the same in containers.

Here it runs on every system: PATH holds only a program named git that reports
its use, and each Python process records what it starts and imports.
"""
import os
import re
import subprocess
import sys
from pathlib import Path

MONITOR = Path(__file__).parents[2] / "tools" / "git_independence" / "monitor"


def test_works_without_git(tmp_path):
    trap, called, log = tmp_path / "bin", tmp_path / "git-was-called", tmp_path / "monitor.log"
    trap.mkdir()
    if os.name == "nt":
        for name in ("git.bat", "git.cmd"):
            (trap / name).write_text(f'@echo called> "{called}"\r\n@exit /b 1\r\n')
    else:
        (trap / "git").write_text(f'#!/bin/sh\necho called > "{called}"\nexit 1\n')
        (trap / "git").chmod(0o755)
    env = {**os.environ, "PATH": str(trap), "DEEP_MONITOR": str(log),
           "PYTHONPATH": os.pathsep.join([str(MONITOR), os.environ.get("PYTHONPATH", "")])}

    def deep(*args, cwd, code=0):
        done = subprocess.run([sys.executable, "-m", "deep", *map(str, args)], cwd=cwd, env=env, capture_output=True,
                              text=True, encoding="utf-8")
        assert done.returncode == code, (args, done.stdout, done.stderr)
        return done.stdout

    source, copy = tmp_path / "source", tmp_path / "copy"
    source.mkdir()
    deep("init", cwd=source)
    (source / "file.txt").write_text("1\n2\n3\n")
    deep("add", "file.txt", cwd=source)
    deep("commit", "-m", "initial", cwd=source)
    deep("clone", source, copy, cwd=tmp_path)
    (copy / "file.txt").write_text("1\n2\nthree\n")
    deep("checkout", "-b", "topic", cwd=copy)
    deep("commit", "-a", "-m", "second", cwd=copy)
    deep("push", "origin", "topic", cwd=copy)
    deep("checkout", "main", cwd=copy)
    (copy / "file.txt").write_text("one\n2\n3\n")
    deep("stash", cwd=copy)
    deep("stash", "pop", cwd=copy)
    deep("commit", "-a", "-m", "other side", cwd=copy)
    deep("merge", "topic", cwd=copy)
    assert (copy / "file.txt").read_text() == "one\n2\nthree\n"
    deep("revert", "-m", "1", "HEAD", cwd=copy)
    deep("tag", "v1", cwd=copy)
    for command in (["pull", "origin", "main"], ["gc"], ["fsck"], ["doctor"], ["repack"], ["log"], ["blame", "file.txt"]):
        deep(*command, cwd=copy)
    # Failures have no fallback either.
    for url in ("https://127.0.0.1:1/x.git", "deep://127.0.0.1:1", tmp_path / "missing"):
        deep("clone", url, tmp_path / "failed", cwd=tmp_path, code=1)
    (copy / ".deepci.yml").write_text("jobs:\n  - name: forbidden\n    command: git status\n")
    deep("pipeline", "run", cwd=copy, code=1)

    assert not called.exists()
    events = [line.split("\t", 1) for line in log.read_text(encoding="utf-8").splitlines()]
    modules = {value.strip("'").partition(".")[0] for kind, value in events if kind == "module"}
    assert "deep" in modules and not modules & {"git", "gitdb", "dulwich", "pygit2", "mercurial", "breezy"}
    assert not [value for kind, value in events if kind == "library" and "git" in value.lower().rsplit("\\", 1)[-1]]
    started = [value for kind, value in events if kind == "process"]
    assert not [value for value in started if re.match(r"\(?['\"]?[^'\",]*\bgit(\.exe)?['\"]", value)]


def test_nothing_turns_the_guard_off():
    """Only tests set ``_active``; the program has no switch for it."""
    source = Path(__file__).parents[2] / "src" / "deep"
    uses = [path.name for path in source.rglob("*.py") if re.search(r"runtime_guard|activate_guard", path.read_text("utf-8"))]
    assert sorted(uses) == ["main.py", "runtime_guard.py"]
    from deep.core import runtime_guard
    assert not hasattr(runtime_guard, "deactivate")


def test_hooks_run_in_a_directory_named_git(tmp_path):
    """The guard looks at the program, not at the directory it starts in."""
    root = tmp_path / "git"
    root.mkdir()

    def deep(*args):
        done = subprocess.run([sys.executable, "-m", "deep", *args], cwd=root, capture_output=True, text=True, encoding="utf-8")
        assert done.returncode == 0, done.stderr

    deep("init")
    (root / ".deep" / "hooks").mkdir(exist_ok=True)
    (root / ".deep" / "hooks" / "pre-commit.py").write_text("open('ran', 'w').close()\n")
    (root / "a.txt").write_text("a")
    deep("add", "a.txt")
    deep("commit", "-m", "with a hook")
    assert (root / "ran").exists()
