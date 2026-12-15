"""
deep.core.benchmark
~~~~~~~~~~~~~~~~~~~
Times everyday commands on a generated repository.

Every command is a separate process, so the numbers include starting the
program. That is what a user waits for.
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


def _write_files(root: Path, count: int) -> None:
    """Text files of about 1 KB, 100 to a directory, the same every time."""
    rng = random.Random(0)
    for i in range(count):
        path = root / f"dir{i // 100:03}" / f"file{i:05}.txt"
        path.parent.mkdir(exist_ok=True)
        path.write_text("".join(f"{rng.getrandbits(128):032x}\n" for _ in range(30)), encoding="ascii")


def measure(tool: List[str], root: Path, files: int, commits: int) -> Dict[str, float]:
    """Seconds per step for a program that takes the same arguments as ``deep``."""
    env = {**os.environ, "DEEP_AUTHOR_NAME": "Bench", "DEEP_AUTHOR_EMAIL": "bench@localhost"}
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


def run_benchmark(files: int = 1000, commits: int = 20) -> Dict[str, float]:
    """Seconds per step for this Deep."""
    directory = tempfile.mkdtemp(prefix="deep-benchmark-")
    try:
        return measure([sys.executable, "-m", "deep"], Path(directory) / "deep", files, commits)
    finally:
        shutil.rmtree(directory, ignore_errors=True)
