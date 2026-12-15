"""cherry-pick and revert, compared with Git where Git is installed."""
import os
import shutil
import subprocess
import sys

import pytest

from deep.cli.main import main
from deep.core.errors import DeepCLIException


@pytest.fixture
def repo(tmp_path, monkeypatch, capsys):
    """main: base, ours. topic: base, fix, more."""
    monkeypatch.chdir(tmp_path)
    main(["init"])
    commit(tmp_path, "base", {"a.txt": "1\n2\n3\n4\n5\n", "b.txt": "b\n"})
    main(["checkout", "-b", "topic"])
    monkeypatch.setenv("DEEP_AUTHOR_NAME", "Topic Author")
    commit(tmp_path, "fix\n\nwith a body", {"a.txt": "1\n2\n3\n4\nFIVE\n", "new/n.txt": "n\n"})
    commit(tmp_path, "more", {"b.txt": "b\nmore\n"})
    monkeypatch.delenv("DEEP_AUTHOR_NAME")
    main(["checkout", "main"])
    commit(tmp_path, "ours", {"a.txt": "ONE\n2\n3\n4\n5\n"})
    capsys.readouterr()
    return tmp_path


def commit(root, message, changes):
    for name, text in changes.items():
        path = root / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(text.encode())
    main(["add", "."])
    main(["commit", "-m", message])


def out(capsys, *args):
    capsys.readouterr()
    main(list(args))
    return capsys.readouterr().out


def fails(capsys, *args):
    with pytest.raises(DeepCLIException) as stopped:
        main(list(args))
    assert stopped.value.code == 1
    return capsys.readouterr().err


def test_cherry_pick_keeps_author_and_message(repo, capsys):
    main(["cherry-pick", "topic~1"])
    assert (repo / "a.txt").read_bytes() == b"ONE\n2\n3\n4\nFIVE\n"
    assert (repo / "new" / "n.txt").exists() and (repo / "b.txt").read_bytes() == b"b\n"
    shown = out(capsys, "show", "HEAD")
    assert "Topic Author" in shown and "with a body" in shown
    assert out(capsys, "status", "--porcelain") == ""
    assert "nothing to commit" in out(capsys, "cherry-pick", "topic~1")


def test_several_commits_and_origin(repo, capsys):
    main(["cherry-pick", "-x", "topic~1", "topic"])
    assert (repo / "b.txt").read_bytes() == b"b\nmore\n"
    assert out(capsys, "log", "--oneline").count("\n") == 4
    assert "(cherry picked from commit " in out(capsys, "show", "HEAD")


def test_revert_takes_the_change_back(repo, capsys):
    before = (repo / "a.txt").read_bytes()
    main(["cherry-pick", "topic~1"])
    main(["revert", "HEAD"])
    assert (repo / "a.txt").read_bytes() == before and not (repo / "new").exists()
    assert 'Revert "fix"' in out(capsys, "log", "-n", "1")
    main(["rollback"])
    assert (repo / "new" / "n.txt").exists()


def test_revert_of_a_merge_needs_a_parent(repo, capsys):
    main(["merge", "topic"])
    assert "-m 1" in fails(capsys, "revert", "HEAD")
    main(["revert", "-m", "1", "HEAD"])
    assert (repo / "a.txt").read_bytes() == b"ONE\n2\n3\n4\n5\n" and not (repo / "new").exists()
    assert "reversing" in out(capsys, "show", "HEAD")
    assert "not a merge" in fails(capsys, "revert", "-m", "1", "main")


@pytest.mark.parametrize("command", ["cherry-pick", "revert"])
def test_conflict(repo, capsys, command):
    commit(repo, "five", {"a.txt": "ONE\n2\n3\n4\nfive\n"})
    if command == "revert":
        commit(repo, "six", {"a.txt": "ONE\n2\n3\n4\nsix\n"})
    target = "topic~1" if command == "cherry-pick" else "HEAD~1"
    clean = (repo / "a.txt").read_bytes()
    assert "not applied yet" in fails(capsys, command, target, "topic")
    assert b"<<<<<<<" in (repo / "a.txt").read_bytes()
    assert f"{command} --abort" in out(capsys, "status").lower()
    for blocked in (["merge", "topic"], ["cherry-pick", "topic"], ["checkout", "topic"], ["commit", "--amend", "-m", "x"]):
        fails(capsys, *blocked)
    assert "conflict" in fails(capsys, "commit", "-m", "x")
    fails(capsys, "merge", "--abort")
    main([command, "--abort"])
    assert (repo / "a.txt").read_bytes() == clean and out(capsys, "status", "--porcelain") == ""

    fails(capsys, command, target)
    (repo / "a.txt").write_bytes(b"resolved\n")
    main(["add", "a.txt"])
    main(["commit"])  # the message is prepared
    shown = out(capsys, "show", "HEAD")
    assert ("Topic Author" in shown) == (command == "cherry-pick")
    assert ("with a body" if command == "cherry-pick" else 'Revert "five"') in shown and "Conflicts" not in shown
    commit(repo, "next", {"b.txt": "next\n"})
    assert "Topic Author" not in out(capsys, "show", "HEAD")
    main(["fsck"])


def test_state_left_by_a_crash_is_not_used(repo, capsys):
    """HEAD moved, but the files of the cherry-pick are still there."""
    commit(repo, "five", {"a.txt": "ONE\n2\n3\n4\nfive\n"})
    fails(capsys, "cherry-pick", "topic~1")
    state = {name: (repo / ".deep" / name).read_bytes() for name in ("CHERRY_PICK_HEAD", "PICK_ONTO", "MERGE_MSG")}
    (repo / "a.txt").write_bytes(b"resolved\n")
    main(["add", "a.txt"])
    main(["commit"])
    for name, data in state.items():
        (repo / ".deep" / name).write_bytes(data)
    assert "in progress" not in out(capsys, "status")
    commit(repo, "next", {"b.txt": "next\n"})
    shown = out(capsys, "show", "HEAD")
    assert "Topic Author" not in shown and "with a body" not in shown
    assert not (repo / ".deep" / "CHERRY_PICK_HEAD").exists()


def test_refuses_to_lose_work(repo, capsys):
    (repo / "a.txt").write_bytes(b"edited\n")
    assert "not clean" in fails(capsys, "cherry-pick", "topic~1")
    (repo / "a.txt").write_bytes(b"ONE\n2\n3\n4\n5\n")
    (repo / "new").mkdir()
    (repo / "new" / "n.txt").write_bytes(b"mine\n")
    fails(capsys, "cherry-pick", "topic~1")
    assert (repo / "new" / "n.txt").read_bytes() == b"mine\n"
    assert "at least one" in fails(capsys, "revert")
    fails(capsys, "cherry-pick", "no-such-commit")


@pytest.mark.skipif(not shutil.which("git"), reason="needs git")
@pytest.mark.parametrize("command", [["cherry-pick", "topic"], ["cherry-pick", "-x", "topic"], ["revert", "--no-edit", "main~1"]])
def test_same_commit_as_git(tmp_path, command):
    """Same history, same clock, same identity: the IDs have to be equal."""
    env = {**os.environ, "GIT_AUTHOR_NAME": "A", "GIT_AUTHOR_EMAIL": "a@example.com", "GIT_COMMITTER_NAME": "C",
           "GIT_COMMITTER_EMAIL": "c@example.com", "DEEP_AUTHOR_NAME": "C", "DEEP_AUTHOR_EMAIL": "c@example.com"}

    def git(*args, when=1700000000, root=tmp_path / "git", author=True):
        date = f"{when} +0200"
        own = {"GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date}
        own.update({} if author else {"GIT_AUTHOR_NAME": "C", "GIT_AUTHOR_EMAIL": "c@example.com"})
        return subprocess.run(["git", "-c", "core.autocrlf=false", *args], cwd=root, check=True, capture_output=True,
                              text=True, encoding="utf-8", env={**env, **own}).stdout.strip()

    (tmp_path / "git").mkdir()
    git("init", "-q", "-b", "main")

    def save(text, message, when):
        (tmp_path / "git" / "f.txt").write_bytes(text.encode())
        git("add", ".")
        git("commit", "-q", "-m", message, when=when)

    save("1\n2\n3\n4\n5\n6\n7\n", "base", 1700000000)
    git("checkout", "-q", "-b", "topic")
    save("1\n2\n3\n4\n5\n6\nSEVEN\n", "topic\n\nbody", 1700000100)
    git("checkout", "-q", "main")
    save("1\n2\n3\nFOUR\n5\n6\n7\n", "second", 1700000200)
    save("ONE\n2\n3\nFOUR\n5\n6\n7\n", "third", 1700000300)

    def deep(*args, cwd):
        return subprocess.run([sys.executable, "-m", "deep", *args], cwd=cwd, capture_output=True, text=True,
                              encoding="utf-8", check=True,
                              env={**env, "DEEP_COMMIT_TIMESTAMP": "1700000400", "DEEP_COMMIT_TIMEZONE": "+0200"}).stdout

    deep("clone", str(tmp_path / "git"), str(tmp_path / "deep"), cwd=tmp_path)
    deep("fetch", "origin", cwd=tmp_path / "deep")
    ours = [arg.replace("topic", "origin/topic") for arg in command if arg != "--no-edit"]
    deep(*ours, cwd=tmp_path / "deep")
    # A revert belongs to who makes it; a cherry-pick keeps the author of the original.
    git(*command, when=1700000400, author=command[0] != "revert")
    expected = git("rev-parse", "HEAD")
    assert deep("log", "-n", "1", cwd=tmp_path / "deep").split()[1] == expected
