"""Deep never needs the git program: these commands run with a PATH that holds nothing."""
import os
import subprocess
import sys


def test_works_without_git_on_path(tmp_path):
    empty = tmp_path / "bin"
    empty.mkdir()
    env = {**os.environ, "PATH": str(empty)}

    def deep(*args, cwd):
        return subprocess.run([sys.executable, "-m", "deep.cli.main", *args], cwd=cwd, env=env, check=True,
                              capture_output=True, text=True, encoding="utf-8").stdout

    source = tmp_path / "source"
    source.mkdir()
    deep("init", cwd=source)
    (source / "file.txt").write_text("hello")
    deep("add", "file.txt", cwd=source)
    deep("commit", "-m", "initial", cwd=source)
    deep("clone", str(source), str(tmp_path / "copy"), cwd=tmp_path)
    assert (tmp_path / "copy" / "file.txt").read_text() == "hello"
    (tmp_path / "copy" / "file.txt").write_text("changed")
    deep("commit", "-a", "-m", "second", cwd=tmp_path / "copy")
    deep("push", "origin", "HEAD:refs/heads/topic", cwd=tmp_path / "copy")
    assert "second" in deep("log", "topic", cwd=source)
