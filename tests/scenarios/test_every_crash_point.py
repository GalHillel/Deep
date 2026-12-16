"""Kills a command before each of its renames and deletions, one after another.

Whatever the moment, the next command has to bring the repository to the state
before or after the operation, never to something in between.
"""
import shutil
import subprocess
import sys

import pytest

from deep.cli.main import main

CRASHING_DEEP = """
import os, sys
left = int(sys.argv[1])

class dying:  # not a function: pathlib of Python 3.9 would bind that as a method
    def __init__(self, function):
        self.function = function

    def __call__(self, *args, **kwargs):
        global left
        if left == 0:
            os._exit(99)
        left -= 1
        return self.function(*args, **kwargs)

os.replace, os.unlink, os.rmdir = dying(os.replace), dying(os.unlink), dying(os.rmdir)
from deep.cli.main import main
main(sys.argv[2:])
"""


def files(root):
    return {path.relative_to(root).as_posix(): path.read_bytes()
            for path in root.rglob("*") if path.is_file() and ".deep" not in path.relative_to(root).parts}


def deep(root, *args):
    result = subprocess.run([sys.executable, "-m", "deep", *args], cwd=root, capture_output=True, text=True, encoding="utf-8")
    assert result.returncode == 0, (args, result.stdout, result.stderr)
    return result.stdout


def head(root):
    return deep(root, "log", "--oneline", "-n", "1").split()[0]


@pytest.mark.slow
@pytest.mark.parametrize("command", [
    ["checkout", "topic"],
    ["merge", "topic"],
    ["merge", "diverged"],
    ["reset", "--hard", "topic"],
    ["rebase", "diverged"],
    ["cherry-pick", "diverged"],
    ["revert", "HEAD~1"],
], ids=" ".join)
def test_every_crash_point(tmp_path, monkeypatch, command):
    origin = tmp_path / "origin"
    origin.mkdir()
    monkeypatch.chdir(origin)
    main(["init"])

    def commit(message, changes):
        for name, text in changes.items():
            path = origin / name
            if text is None:
                path.unlink()
            else:
                path.parent.mkdir(exist_ok=True)
                path.write_text(text)
        main(["add", "-A"])
        main(["commit", "-m", message])

    commit("base", {"a.txt": "1", "b.txt": "1", "gone/c.txt": "1"})
    main(["checkout", "-b", "diverged"])
    commit("diverged", {"d.txt": "1", "b.txt": "2"})
    main(["checkout", "main"])
    if command[-1] == "diverged":
        commit("ours", {"a.txt": "3"})
    if command[0] == "revert":
        commit("to revert", {"b.txt": "3", "f.txt": "1"})
        commit("after it", {"a.txt": "3"})
    main(["checkout", "-b", "topic"])
    commit("topic", {"a.txt": "2", "gone/c.txt": None, "new/e.txt": "1"})
    main(["checkout", "main"])

    finished = tmp_path / "finished"
    shutil.copytree(origin, finished)
    deep(finished, *command)
    before, after = files(origin), files(finished)
    old_head = head(origin)
    assert before != after

    outcomes = set()
    for point in range(200):
        work = tmp_path / f"work{point}"
        shutil.copytree(origin, work)
        crashed = subprocess.run([sys.executable, "-c", CRASHING_DEEP, str(point), *command],
                                 cwd=work, capture_output=True, text=True, encoding="utf-8")
        assert deep(work, "status", "--porcelain") == "", (point, crashed.stderr)
        state = files(work)
        assert state in (before, after), point
        assert (state == after) == (head(work) != old_head), point
        deep(work, "fsck")
        outcomes.add(state == after)
        shutil.rmtree(work)
        if crashed.returncode != 99:
            assert crashed.returncode == 0 and state == after
            break
    assert outcomes == {True, False} and point > 5
