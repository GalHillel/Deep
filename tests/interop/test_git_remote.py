"""Clone, fetch, pull and push between Deep and real Git."""

import base64
import random

import pytest

from .conftest import deep, git


@pytest.fixture
def work(tmp_path, remote):
    """A Git working copy with some history, pushed to the remote."""
    path = tmp_path / "git-work"
    git(tmp_path, "init", str(path))
    (path / "src").mkdir()
    (path / "README.md").write_bytes("hello\n".encode("utf-8"))
    (path / "src" / "ünïcode name.txt").write_bytes("שלום\n".encode("utf-8"))
    (path / "data.bin").write_bytes(random.Random(1).randbytes(200_000))
    git(path, "add", ".")
    git(path, "commit", "-m", "first")
    lines = [f"line {i}" for i in range(2000)]
    for i in range(12):  # similar versions, so that Git sends deltas
        lines[i * 100] = f"changed {i}"
        (path / "big.txt").write_bytes(("\n".join(lines) + "\n").encode("utf-8"))
        git(path, "add", ".")
        git(path, "commit", "-m", f"change {i}\n\nbody {i}")
    git(path, "tag", "light")
    git(path, "tag", "-a", "v1.0", "-m", "release")
    git(path, "checkout", "-b", "feature/x")
    (path / "feature.txt").write_bytes("f\n".encode("utf-8"))
    git(path, "add", ".")
    git(path, "commit", "-m", "feature")
    git(path, "checkout", "main")
    git(path, "merge", "--no-ff", "-m", "merge feature", "feature/x")
    git(path, "remote", "add", "origin", str(remote.bare))
    git(path, "push", "origin", "--all")
    git(path, "push", "origin", "--tags")
    git(remote.bare, "gc", "--quiet")
    return path


def tree_of(path, skip=(".git", ".deep")):
    return {p.relative_to(path).as_posix(): p.read_bytes() for p in path.rglob("*")
            if p.is_file() and p.relative_to(path).parts[0] not in skip}


@pytest.mark.parametrize("kind", ["http", "ssh", "bare", "worktree"])
def test_clone_is_identical(tmp_path, remote, work, kind):
    url = {"bare": str(remote.bare), "worktree": str(work)}.get(kind) or getattr(remote, kind)
    deep(tmp_path, "clone", url, "copy")
    copy = tmp_path / "copy"
    assert tree_of(copy) == tree_of(work)
    assert deep(copy, "status", "--porcelain") == ""
    assert git(work, "rev-parse", "HEAD") in deep(copy, "log", "-n", "1")
    assert set(deep(copy, "tag").split()) >= {"light", "v1.0"}
    assert "0 problem" in (out := deep(copy, "fsck").lower()) or "error" not in out
    refs = dict(reversed(line.split("\t")) for line in deep(copy, "ls-remote", "origin").splitlines())
    expected = remote.refs()
    assert {k: v for k, v in refs.items() if k != "HEAD"} == expected


@pytest.mark.parametrize("kind", ["http", "ssh"])
def test_push_is_accepted_by_git(tmp_path, remote, work, kind):
    deep(tmp_path, "clone", getattr(remote, kind), "copy")
    copy = tmp_path / "copy"
    (copy / "new.txt").write_bytes("from deep\n".encode("utf-8"))
    (copy / "README.md").unlink()
    deep(copy, "add", ".")
    deep(copy, "commit", "-m", "from deep")
    deep(copy, "push")
    deep(copy, "branch", "topic/y")
    deep(copy, "tag", "-a", "v2.0", "-m", "second")
    deep(copy, "push", "origin", "topic/y")
    deep(copy, "push", "--tags")
    git(remote.bare, "fsck", "--strict", "--full")
    git(work, "pull", "origin", "main")
    assert tree_of(work) == tree_of(copy)
    refs = remote.refs()
    assert refs["refs/heads/topic/y"] == refs["refs/heads/main"]
    assert git(remote.bare, "cat-file", "-t", refs["refs/tags/v2.0"]) == "tag"


@pytest.mark.parametrize("kind", ["http", "ssh", "worktree"])
def test_fetch_and_pull(tmp_path, remote, work, kind):
    url = str(work) if kind == "worktree" else getattr(remote, kind)
    deep(tmp_path, "clone", url, "copy")
    copy = tmp_path / "copy"
    (work / "README.md").write_bytes("hello again\n".encode("utf-8"))
    git(work, "commit", "-am", "update")
    git(work, "tag", "-a", "v1.1", "-m", "x")
    git(work, "push", "origin", "main", "--tags")
    assert "main" in deep(copy, "fetch")
    assert (copy / "README.md").read_text() == "hello\n"
    (copy / "mine.txt").write_bytes("mine\n".encode("utf-8"))
    deep(copy, "add", ".")
    deep(copy, "commit", "-m", "mine")
    deep(copy, "pull")
    assert (copy / "README.md").read_text() == "hello again\n"
    assert (copy / "mine.txt").exists()
    assert "v1.1" in deep(copy, "tag")
    assert "Already up to date" in deep(copy, "pull")


def test_rejected_pushes(tmp_path, remote, work):
    deep(tmp_path, "clone", remote.http, "copy")
    copy = tmp_path / "copy"
    git(work, "commit", "--allow-empty", "-m", "theirs")
    git(work, "push", "origin", "main")
    before = remote.refs()
    (copy / "a.txt").write_text("a")
    deep(copy, "add", ".")
    deep(copy, "commit", "-m", "ours")
    result = deep(copy, "push", ok=False)
    assert result.returncode == 1 and "pull" in result.stderr
    assert remote.refs() == before
    # The server can refuse as well; that must not be reported as success.
    hook = remote.bare / "hooks" / "update"
    hook.write_bytes("#!/bin/sh\necho no entry >&2\nexit 1\n".encode("utf-8"))
    hook.chmod(0o755)
    deep(copy, "pull")
    result = deep(copy, "push", ok=False)
    assert result.returncode == 1
    assert "rejected" in result.stderr and "remote: no entry" in result.stderr
    assert remote.refs() == before
    hook.unlink()
    deep(copy, "push", "--force")
    git(remote.bare, "fsck", "--strict")


def test_shallow_clone_then_push_and_deepen(tmp_path, remote, work):
    deep(tmp_path, "clone", remote.http, "copy", "--depth", "2")
    copy = tmp_path / "copy"
    assert tree_of(copy) == tree_of(work)
    expected = int(git(work, "rev-list", "--count", "HEAD"))
    count = deep(copy, "log", "--oneline").count("\n") + 1
    assert 2 <= count < expected
    deep(copy, "fsck")
    (copy / "s.txt").write_text("s")
    deep(copy, "add", ".")
    deep(copy, "commit", "-m", "from shallow")
    deep(copy, "push")
    git(remote.bare, "fsck", "--strict")
    git(work, "pull", "origin", "main")


def test_show_and_pick_at_the_edge_of_a_shallow_clone(tmp_path, remote, work):
    deep(tmp_path, "clone", "--depth", "1", remote.http, "edge")
    shown = deep(tmp_path / "edge", "show", "HEAD")
    assert "new file mode" in shown
    failed = deep(tmp_path / "edge", "revert", "HEAD", ok=False)
    assert failed.returncode == 1 and "shallow clone" in failed.stderr


def test_partial_clone_compares_with_few_requests(tmp_path, remote, work):
    for i in range(12):
        (work / f"many{i}.txt").write_text("one\n")
    git(work, "add", ".")
    git(work, "commit", "-m", "many")
    for i in range(12):
        (work / f"many{i}.txt").write_text("two\n")
    git(work, "commit", "-a", "-m", "many again")
    git(work, "push", remote.bare.as_posix(), "HEAD:refs/heads/main")
    deep(tmp_path, "clone", "--filter", "blob:none", remote.http, "partial")
    remote.server.requests = 0
    assert deep(tmp_path / "partial", "show", "HEAD").count("+two") == 12
    assert remote.server.requests <= 3


def test_partial_clone_fetches_files_on_demand(tmp_path, remote, work):
    deep(tmp_path, "clone", remote.http, "copy", "--filter", "blob:none")
    copy = tmp_path / "copy"
    assert tree_of(copy) == tree_of(work)
    deep(copy, "fsck")
    assert "+changed 5" in deep(copy, "diff", "HEAD~8", "HEAD~7") + deep(copy, "show", "HEAD~7")
    (work / "big.txt").write_bytes("new\n".encode("utf-8"))
    git(work, "commit", "-am", "later")
    git(work, "push", "origin", "main")
    deep(copy, "pull")
    assert tree_of(copy) == tree_of(work)


def test_empty_remote_and_first_push(tmp_path, remote):
    result = deep(tmp_path, "clone", remote.http, "copy", ok=False)
    assert result.returncode == 0 and "empty" in result.stderr
    copy = tmp_path / "copy"
    (copy / "a.txt").write_bytes("a\n".encode("utf-8"))
    deep(copy, "add", ".")
    deep(copy, "commit", "-m", "start")
    deep(copy, "push", "-u", "origin", "main")
    git(tmp_path, "clone", str(remote.bare), "back")
    assert (tmp_path / "back" / "a.txt").read_text() == "a\n"


def test_pull_into_empty_repository(tmp_path, remote, work):
    new = tmp_path / "new"
    new.mkdir()
    deep(new, "init")
    deep(new, "remote", "add", "origin", remote.http)
    deep(new, "pull", "origin", "main")
    assert tree_of(new) == tree_of(work)


def test_token_is_sent_only_where_it_belongs(tmp_path, remote, work):
    remote.server.token = "Basic " + base64.b64encode(b"x-access-token:s3cret").decode()
    result = deep(tmp_path, "clone", remote.http, "copy", ok=False, env={"GH_TOKEN": "s3cret"})
    assert result.returncode == 1 and "denied access" in result.stderr
    assert not (tmp_path / "copy").exists()
    deep(tmp_path, "clone", remote.http, "copy",
         env={"DEEP_TOKEN": "s3cret", "DEEP_TOKEN_HOST": "127.0.0.1"})


def test_failed_clone_leaves_nothing(tmp_path, remote):
    result = deep(tmp_path, "clone", remote.http.replace("remote.git", "missing.git"), "copy", ok=False)
    assert result.returncode == 1 and "not found" in result.stderr
    assert not (tmp_path / "copy").exists()


def test_linked_worktree_and_submodule_entry(tmp_path, remote, work):
    git(work, "update-index", "--add", "--cacheinfo", "160000," + "1" * 40 + ",sub")
    git(work, "commit", "-m", "submodule")
    git(work, "worktree", "add", str(tmp_path / "linked"), "feature/x")
    deep(tmp_path, "clone", str(tmp_path / "linked"), "copy")
    assert "feature/x" in deep(tmp_path / "copy", "branch")
    (tmp_path / "copy" / "z").write_text("z")
    deep(tmp_path / "copy", "checkout", "-b", "m2", "origin/main", ok=False)


@pytest.mark.parametrize("kind", ["http", "ssh", "bare"])
def test_pull_request_refs_are_not_cloned(tmp_path, remote, work, kind):
    """GitHub lists refs/pull/N/merge, a commit that is on no branch."""
    merge = git(work, "commit-tree", "HEAD^{tree}", "-p", "HEAD", "-m", "test merge")
    git(work, "push", "origin", f"{merge}:refs/pull/1/merge")
    deep(tmp_path, "clone", {"bare": str(remote.bare)}.get(kind) or getattr(remote, kind), "copy")
    copy = tmp_path / "copy"
    assert tree_of(copy) == tree_of(work)
    deep(copy, "fetch")
    deep(copy, "fsck")
