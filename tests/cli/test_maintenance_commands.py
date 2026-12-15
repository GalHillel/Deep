"""gc, repack, fsck, verify, doctor, maintenance, ultra, migrate, audit, rollback and server on real repositories."""
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import urllib.request

import pytest

from deep.cli.main import main
from deep.core.errors import DeepCLIException
from deep.core.refs import get_branch, resolve_head
from deep.core.worktree import commit_files
from deep.storage.objects import read_object
from deep.utils.logger import shutdown_logging


def run(capsys, *args):
    """The exit code and the output of one command."""
    capsys.readouterr()
    code = 0
    try:
        main(list(args))
    except SystemExit as exc:
        code = exc.code or 0
    out = capsys.readouterr()
    return code, out.out + out.err


@pytest.fixture
def repo(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    monkeypatch.chdir(root)
    main(["init"])
    for i in range(3):
        (root / "a.txt").write_text(f"version {i}\n" + "line\n" * 50)
        (root / f"f{i}.txt").write_text(f"file {i}\n")
        main(["add", "."])
        main(["commit", "-m", f"commit {i}"])
    return root


def contents(root):
    """Everything that is reachable from HEAD, read through the object store."""
    objects, result = root / ".deep" / "objects", {}
    sha = resolve_head(root / ".deep")
    while sha:
        result[sha] = {path: read_object(objects, blob).data
                       for path, (_, blob) in commit_files(objects, sha).items()}
        parents = read_object(objects, sha).parent_shas
        sha = parents[0] if parents else None
    return result


def loose(root):
    return [p for p in (root / ".deep" / "objects").rglob("*")
            if p.is_file() and re.fullmatch(r"[0-9a-f]{36,38}", p.name)]


def damage(path):
    path.chmod(0o644)
    data = bytearray(path.read_bytes())
    data[len(data) // 2] ^= 0xFF
    path.write_bytes(bytes(data))


@pytest.mark.parametrize("command", [["gc"], ["repack"], ["ultra"], ["maintenance", "--force"]])
def test_packing_keeps_every_version(repo, capsys, command):
    before = contents(repo)
    assert len(before) == 3 and loose(repo)
    code, out = run(capsys, *command)
    assert code == 0, out
    assert list((repo / ".deep" / "objects" / "pack").glob("*.pack"))
    assert contents(repo) == before
    assert run(capsys, "fsck")[0] == 0
    assert run(capsys, "status")[1].count("modified") == 0
    assert run(capsys, *command)[0] == 0  # again, now with a pack
    assert contents(repo) == before


def test_gc_keeps_staged_content_and_moves_unused_objects(repo, capsys):
    (repo / "staged.txt").write_bytes(b"only staged\n")
    main(["add", "staged.txt"])
    (repo / "junk.txt").write_text("not used by anything\n")
    main(["add", "junk.txt"])
    main(["rm", "--cached", "-f", "junk.txt"])
    code, out = run(capsys, "gc", "--dry-run")
    assert code == 0 and "dry-run" in out and not (repo / ".deep" / "quarantine").exists()
    assert run(capsys, "gc", "--prune", "0")[0] == 0
    (repo / "staged.txt").unlink()
    main(["commit", "-m", "keeps the staged file"])
    assert contents(repo)[resolve_head(repo / ".deep")]["staged.txt"] == b"only staged\n"
    assert any(p.is_file() for p in (repo / ".deep" / "quarantine").rglob("*"))


def test_damage_is_found_and_reported(repo, capsys):
    assert run(capsys, "fsck")[0] == 0
    assert run(capsys, "verify", "--all")[0] == 0
    assert run(capsys, "doctor")[0] == 0
    damage(loose(repo)[0])
    assert run(capsys, "fsck")[0] == 1
    assert run(capsys, "verify", "--all")[0] == 2
    assert run(capsys, "doctor")[0] == 1
    code, out = run(capsys, "doctor", "--fix")
    assert code == 1 and "Still broken" in out  # moving the object away does not bring it back


def test_repack_refuses_a_damaged_repository(repo, capsys):
    damage(loose(repo)[0])
    before = {p: p.read_bytes() for p in loose(repo)}
    assert run(capsys, "repack")[0] != 0
    assert {p: p.read_bytes() for p in loose(repo)} == before
    assert not list((repo / ".deep" / "objects" / "pack").glob("*.pack"))


def test_damaged_pack_is_found(repo, capsys):
    assert run(capsys, "repack")[0] == 0
    damage(next((repo / ".deep" / "objects" / "pack").glob("*.pack")))
    assert run(capsys, "fsck")[0] == 1


def test_maintenance_runs_once_a_day(repo, capsys):
    assert "complete" in run(capsys, "maintenance", "--force")[1]
    assert "nothing to do" in run(capsys, "maintenance")[1]


def test_migrate_upgrades_once(repo, capsys):
    before = contents(repo)
    main(["config", "core.format_version", "1"])
    assert "migrated" in run(capsys, "migrate")[1]
    assert contents(repo) == before and run(capsys, "fsck")[0] == 0
    assert "No migration needed" in run(capsys, "migrate")[1]


def test_audit_chain(repo, capsys):
    assert "commit" in run(capsys, "audit")[1]
    assert "valid" in run(capsys, "audit", "report")[1]
    log = next(p for p in (repo / ".deep").glob("audit*") if p.is_file())
    log.write_text(log.read_text(encoding="utf-8").replace("commit", "comMit", 1), encoding="utf-8")
    assert run(capsys, "verify")[0] == 2


def test_rollback_undoes_the_last_commit(repo, capsys):
    head = resolve_head(repo / ".deep")
    parent = read_object(repo / ".deep" / "objects", head).parent_shas[0]
    (repo / "a.txt").write_text("not committed\n")
    assert run(capsys, "rollback")[0] != 0  # local changes are not thrown away
    assert get_branch(repo / ".deep", "main") == head
    main(["reset", "--hard", "HEAD"])
    assert run(capsys, "rollback", "--verify")[0] == 0
    assert get_branch(repo / ".deep", "main") == parent
    assert (repo / "a.txt").read_text().startswith("version 1")
    assert run(capsys, "reset", "--hard", head)[0] == 0  # and back


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.mark.network
def test_server(repo, tmp_path, capsys):
    web, daemon = free_port(), free_port()
    try:
        code, out = run(capsys, "server", "start", "--port", str(web), "--daemon-port", str(daemon))
        assert code == 0, out
        assert "running" in run(capsys, "server", "status")[1]
        with urllib.request.urlopen(f"http://127.0.0.1:{web}/api/health", timeout=10) as reply:
            assert json.load(reply)["data"]["pid"] != os.getpid()
        assert run(capsys, "clone", f"deep://127.0.0.1:{daemon}", str(tmp_path / "copy"))[0] == 0
        assert contents(tmp_path / "copy") == contents(repo)
    finally:
        run(capsys, "server", "stop")
    assert not (repo / ".deep" / "server.json").exists()
    assert "not running" in run(capsys, "server", "status")[1].lower()


def test_moved_repository_still_works(repo, tmp_path, monkeypatch, capsys):
    before = contents(repo)
    monkeypatch.chdir(tmp_path)
    shutdown_logging()  # Windows does not move a directory with an open file
    shutil.move(str(repo), str(tmp_path / "elsewhere"))
    monkeypatch.chdir(tmp_path / "elsewhere")
    assert run(capsys, "status")[0] == 0
    assert contents(tmp_path / "elsewhere") == before


def test_outside_a_repository(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for command in (["gc"], ["fsck"], ["verify"], ["doctor"], ["ultra"], ["audit"], ["server", "status"]):
        with pytest.raises(DeepCLIException):
            main(command)
    assert list(tmp_path.iterdir()) == []


def test_nested_repositories_are_not_added(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    main(["init"])
    for name in ("with-git/.git", "with-deep/.deep"):
        (tmp_path / name).mkdir(parents=True)
        (tmp_path / name).parent.joinpath("inner.txt").write_text("x")
    (tmp_path / "outer.txt").write_text("x")
    main(["add", "."])
    err = capsys.readouterr().err
    assert "with-git is a repository of its own" in err and "with-deep is a repository of its own" in err
    main(["status", "--porcelain"])
    out = capsys.readouterr().out
    assert "outer.txt" in out and "inner.txt" not in out


def test_fetch_from_a_missing_directory(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    main(["init"])
    with pytest.raises(SystemExit):
        main(["fetch", "../nothing-here"])
    err = capsys.readouterr().err
    assert "no repository at" in err and "internal" not in err


def test_reset_unstages_files(tmp_path, monkeypatch, capsys):
    """``reset FILE`` changes the index only, and never moves the branch by mistake."""
    monkeypatch.chdir(tmp_path)
    main(["init"])
    for name in ("a.txt", "b.txt", "gone.txt"):
        (tmp_path / name).write_text("1")
    main(["add", "."])
    main(["commit", "-m", "one"])
    for name in ("a.txt", "b.txt"):
        (tmp_path / name).write_text("2")
    (tmp_path / "gone.txt").unlink()
    (tmp_path / "new").mkdir()
    (tmp_path / "new" / "c.txt").write_text("3")
    main(["add", "-A"])
    capsys.readouterr()

    main(["reset", "a.txt", "gone.txt", "new"])
    assert "unstaged 3 files" in capsys.readouterr().out
    main(["status", "--porcelain"])
    assert sorted(capsys.readouterr().out.splitlines()) == [" D gone.txt", " M a.txt", "?? new/c.txt", "M  b.txt"]
    assert (tmp_path / "a.txt").read_text() == "2"

    main(["reset", "gone.txt"])  # only the commit has it
    main(["reset", "HEAD", "b.txt"])
    capsys.readouterr()
    main(["status", "--porcelain"])
    assert " M b.txt" in capsys.readouterr().out

    main(["branch", "a.txt"])
    for arguments in (["a.txt"], ["nothing"], ["--hard", "HEAD", "b.txt"]):
        with pytest.raises(DeepCLIException):
            main(["reset", *arguments])
    assert (tmp_path / "b.txt").read_text() == "2"


def test_stash_message_as_in_git(repo, capsys):
    (repo / "a.txt").write_text("unfinished\n")
    assert run(capsys, "stash", "push", "-m", "half done")[0] == 0
    assert "half done" in run(capsys, "stash", "list")[1]
    assert run(capsys, "stash", "pop", "-m", "x")[0] == 1
    assert run(capsys, "stash", "pop")[0] == 0
    assert (repo / "a.txt").read_text() == "unfinished\n"


def test_output_to_a_closed_pipe(tmp_path):
    """``deep log | head`` ends without an error message."""
    run = lambda *args, **kwargs: subprocess.Popen([sys.executable, "-m", "deep", *args], cwd=tmp_path, **kwargs)
    run("init", stdout=subprocess.DEVNULL).wait()
    (tmp_path / "long.txt").write_text("line\n" * 50000)
    run("add", "long.txt", stdout=subprocess.DEVNULL).wait()
    process = run("diff", "--staged", stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    process.stdout.readline()
    process.stdout.close()
    assert process.stderr.read() == b""
    assert process.wait() == 0
