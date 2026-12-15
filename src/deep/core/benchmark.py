"""
deep.core.benchmark
~~~~~~~~~~~~~~~~~~~
Times everyday commands on a generated repository.

Deep, and Git when it is compared, run as separate processes, so the numbers
include starting the program. That is what a user waits for.
"""

from __future__ import annotations

import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Dict, List

from deep.core import runtime_guard


def _write_files(root: Path, count: int) -> None:
    """Text files of about 1 KB, 100 to a directory, the same every time."""
    rng = random.Random(0)
    for i in range(count):
        path = root / f"dir{i // 100:03}" / f"file{i:05}.txt"
        path.parent.mkdir(exist_ok=True)
        path.write_text("".join(f"{rng.getrandbits(128):032x}\n" for _ in range(30)), encoding="ascii")


def _measure(tool: List[str], root: Path, files: int, commits: int) -> Dict[str, float]:
    env = {**os.environ, "GIT_AUTHOR_NAME": "Bench", "GIT_AUTHOR_EMAIL": "bench@localhost",
           "GIT_COMMITTER_NAME": "Bench", "GIT_COMMITTER_EMAIL": "bench@localhost"}
    times: Dict[str, float] = {}

    def run(label: str, *args: str) -> None:
        start = time.perf_counter()
        subprocess.run([*tool, *args], cwd=root, env=env, check=True, stdout=subprocess.DEVNULL,
                       stderr=subprocess.PIPE)
        times[label] = times.get(label, 0.0) + time.perf_counter() - start

    root.mkdir()
    _write_files(root, files)
    run("init", "init")
    run(f"add {files} files", "add", ".")
    run(f"commit {files} files", "commit", "-m", "all files")
    run("status, nothing changed", "status")
    changed = root / "dir000" / "file00000.txt"
    for i in range(commits):
        with changed.open("a", encoding="ascii") as f:
            f.write(f"line {i}\n")
        run(f"{commits} small commits (add + commit)", "add", "dir000/file00000.txt")
        run(f"{commits} small commits (add + commit)", "commit", "-m", f"change {i}")
    run("log", "log")
    run("diff of one commit", "show", "HEAD")
    run("create and switch branch", "checkout", "-b", "topic")
    return times


def run_benchmark(files: int = 1000, commits: int = 20, compare_git: bool = False) -> Dict[str, Dict[str, float]]:
    """Seconds per step, for ``deep`` and optionally ``git``."""
    tools = {"deep": [sys.executable, "-m", "deep"]}
    if compare_git:
        git = shutil.which("git")
        if git is None:
            raise FileNotFoundError("git is not installed, so there is nothing to compare with")
        tools["git"] = [git]
        runtime_guard.deactivate()  # asked for: git is only measured
    directory = tempfile.mkdtemp(prefix="deep-benchmark-")
    try:
        return {name: _measure(tool, Path(directory) / name, files, commits) for name, tool in tools.items()}
    finally:
        shutil.rmtree(directory, ignore_errors=True)
