"""The same work done with Git and with Deep gives the same object IDs."""
import os
import shutil
import subprocess
import sys

import pytest

pytestmark = pytest.mark.skipif(not shutil.which("git"), reason="needs git")


def test_same_ids_as_git(tmp_path):
    who = {"GIT_AUTHOR_NAME": "Zoë", "GIT_AUTHOR_EMAIL": "z@example.com", "GIT_COMMITTER_NAME": "Zoë",
           "GIT_COMMITTER_EMAIL": "z@example.com", "DEEP_AUTHOR_NAME": "Zoë", "DEEP_AUTHOR_EMAIL": "z@example.com"}
    clock = 1700000000
    roots = {"git": tmp_path / "git", "deep": tmp_path / "deep"}

    def run(tool, *args):
        env = {**os.environ, **who, "GIT_AUTHOR_DATE": f"{clock} -0330", "GIT_COMMITTER_DATE": f"{clock} -0330",
               "DEEP_COMMIT_TIMESTAMP": str(clock), "DEEP_COMMIT_TIMEZONE": "-0330"}
        program = ["git", "-c", "core.autocrlf=false"] if tool == "git" else [sys.executable, "-m", "deep"]
        done = subprocess.run([*program, *args], cwd=roots[tool], env=env, capture_output=True, text=True,
                              encoding="utf-8")
        assert done.returncode == 0, (tool, args, done.stdout, done.stderr)
        return done.stdout

    def both(*args):
        for tool in roots:
            run(tool, *args)

    def write(name, data):
        for root in roots.values():
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_bytes(data)

    def same():
        expected = run("git", "log", "-n", "1", "--format=%H").strip()
        assert run("deep", "log", "-n", "1").split()[1] == expected

    for root in roots.values():
        root.mkdir()
    run("git", "init", "-q", "-b", "main")
    run("deep", "init")
    write("a.txt", b"one\ntwo\nthree\n")
    write("dir/שלום.bin", bytes(range(256)))
    write("dir.txt", b"crlf\r\n")
    both("add", ".")
    both("commit", "-m", "First")
    same()
    clock += 60
    both("checkout", "-b", "topic")
    write("a.txt", b"one\ntwo\nTHREE\n")
    both("add", "a.txt")
    both("commit", "-m", "Subject\n\nBody with ünicode\n\n- item")
    same()
    clock += 60
    both("checkout", "main")
    write("a.txt", b"ONE\ntwo\nthree\n")
    both("add", "a.txt")
    both("commit", "-m", "Other side\n")
    both("merge", "-m", "Join topic", "topic")
    same()
    clock += 60
    both("commit", "--amend", "-m", "Join topic, amended")
    same()
    both("tag", "-a", "v1", "-m", "Version 1")
    tag = run("git", "rev-parse", "v1").strip()
    assert (roots["deep"] / ".deep" / "refs" / "tags" / "v1").read_text().strip() == tag
    clock += 60
    both("checkout", "topic")
    write("b.txt", b"b\n")
    both("add", "b.txt")
    both("commit", "-m", "To be rebased")
    both("rebase", "main")
    same()
