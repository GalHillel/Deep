"""Blame, compared with Git on a history that has a merge."""
import shutil
import subprocess

import pytest

from deep.cli.main import main
from deep.core import runtime_guard


def deep(capsys, *args):
    capsys.readouterr()
    main(list(args))
    return capsys.readouterr().out


@pytest.fixture
def history(tmp_path, monkeypatch, capsys):
    """Lines from four commits: two on main, one on a branch, and one after the merge."""
    monkeypatch.chdir(tmp_path)
    path = tmp_path / "f.txt"
    main(["init"])

    def commit(message, text):
        path.write_bytes(text.encode())
        main(["add", "f.txt"])
        main(["commit", "-m", message])
        return deep(capsys, "log", "--oneline", "-n", "1").split()[0]

    ids = {"c1": commit("c1", "a\nb\nc\nd\ne\nf\n")}
    main(["checkout", "-b", "topic"])
    ids["topic"] = commit("topic", "a\nb\nc\nd\ne\nF\n")
    main(["checkout", "main"])
    ids["c2"] = commit("c2", "A\nb\nc\nd\ne\nf\n")
    main(["merge", "topic"])
    ids["c3"] = commit("c3", "A\nb\nnew\nc\nd\ne\nF\n")
    return tmp_path, ids


def test_blame_follows_both_sides_of_a_merge(history, capsys):
    _, ids = history
    lines = deep(capsys, "blame", "f.txt").splitlines()
    owners = [line[:7] for line in lines]
    expected = ["c2", "c1", "c3", "c1", "c1", "c1", "topic"]
    assert owners == [ids[name][:7] for name in expected]
    assert [line.rsplit(") ", 1)[1] for line in lines] == ["A", "b", "new", "c", "d", "e", "F"]
    assert len(deep(capsys, "blame", "f.txt", "HEAD~1").splitlines()) == 6


@pytest.mark.skipif(not shutil.which("git"), reason="needs git")
def test_same_as_git(tmp_path, monkeypatch, capsys):
    """The same history made by Git, cloned, and blamed by both."""
    source = tmp_path / "source"
    source.mkdir()

    def git(*args):
        runtime_guard._active = False
        return subprocess.run(["git", "-c", "user.name=A", "-c", "user.email=a@example.com",
                               "-c", "core.autocrlf=false", *args],
                              cwd=source, check=True, capture_output=True, text=True, encoding="utf-8").stdout

    def commit(message, text):
        (source / "f.txt").write_bytes(text.encode())
        git("add", "f.txt")
        git("commit", "-q", "-m", message)

    git("init", "-q", "-b", "main")
    commit("c1", "a\nb\nc\nd\ne\nf\n")
    git("checkout", "-q", "-b", "topic")
    commit("topic", "a\nb\nc\nd\ne\nF\n")
    git("checkout", "-q", "main")
    commit("c2", "A\nb\nc\nd\ne\nf\n")
    git("merge", "-q", "-m", "merge", "topic")
    commit("c3", "A\nb\nnew\nc\nd\ne\nF\n")
    expected = git("blame", "-l", "--root", "f.txt").splitlines()

    monkeypatch.chdir(tmp_path)
    main(["clone", str(source), "copy"])
    monkeypatch.chdir(tmp_path / "copy")
    assert [line[:8] for line in deep(capsys, "blame", "f.txt").splitlines()] == [line[:8] for line in expected]


def test_errors(history, capsys):
    root, _ = history
    (root / "bin").write_bytes(b"\0\1")
    main(["add", "bin"])
    main(["commit", "-m", "binary"])
    for args in (["none.txt"], ["bin"], ["../f.txt"], ["f.txt", "nope"]):
        with pytest.raises(SystemExit):
            main(["blame", *args])
