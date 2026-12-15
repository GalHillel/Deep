"""What must be refused: pushes without permission, unsigned fallbacks, tokens for other hosts."""
import http.server
import json
import os
import re
import subprocess
import sys
import threading

import pytest

from deep.cli.main import main
from deep.core.errors import DeepCLIException
from deep.core.refs import resolve_head
from deep.network.client import get_remote_client


def deep(*args, cwd, code=0):
    done = subprocess.run([sys.executable, "-m", "deep", *map(str, args)], cwd=cwd, capture_output=True, text=True,
                          encoding="utf-8")
    assert done.returncode == code, (args, done.stdout, done.stderr)
    return done.stdout + done.stderr


@pytest.fixture
def served(tmp_path):
    """A repository behind a daemon, and a clone of it with one more commit."""
    server = tmp_path / "server"
    server.mkdir()
    deep("init", cwd=server)
    (server / "a.txt").write_text("a\n")
    deep("add", ".", cwd=server)
    deep("commit", "-m", "first", cwd=server)
    daemon = subprocess.Popen([sys.executable, "-u", "-m", "deep", "daemon", "--port", "0"], cwd=server,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8")
    port = next(re.search(r"(\d+)\D*$", line).group(1) for line in daemon.stdout if "listening" in line)
    url = f"deep://127.0.0.1:{port}"
    clone = tmp_path / "clone"
    deep("clone", url, clone, cwd=tmp_path)
    (clone / "a.txt").write_text("b\n")
    (clone / "large.bin").write_bytes(os.urandom(3_000_000))  # still being sent when the answer comes
    deep("add", ".", cwd=clone)
    deep("commit", "-a", "-m", "second", cwd=clone)
    yield server, clone, url
    daemon.kill()
    daemon.wait()


def test_push_to_the_daemon_needs_permission(served):
    server, clone, url = served
    before = resolve_head(server / ".deep")
    assert "permission denied" in deep("push", url, "main:topic", cwd=clone, code=1)
    assert resolve_head(server / ".deep") == before
    (server / ".deep" / "permissions.json").write_text(json.dumps({"anonymous": "contributor"}))
    deep("push", url, "main:topic", cwd=clone)
    assert (server / ".deep" / "refs" / "heads" / "topic").read_text().strip() == resolve_head(clone / ".deep")


def test_daemon_serves_only_its_own_repositories(served):
    server, _, url = served
    outside = server.parent / "outside"
    outside.mkdir()
    deep("init", cwd=outside)
    for name in ("../outside", "../../outside", str(outside)):
        assert deep("ls-remote", f"{url}/{name}", cwd=server, code=1)


def test_commit_that_cannot_be_signed_is_not_made(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    main(["init"])
    (tmp_path / "a.txt").write_text("a\n")
    main(["add", "."])

    def broken(self, content):
        raise RuntimeError("no key")

    monkeypatch.setattr("deep.core.security.CommitSigner.sign", broken)
    with pytest.raises(DeepCLIException):
        main(["commit", "--sign", "-m", "signed"])
    assert resolve_head(tmp_path / ".deep") is None
    main(["fsck"])


def test_token_does_not_follow_a_redirect(tmp_path, monkeypatch):
    seen = {}

    def server(name, answer):
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                seen[name] = self.headers.get("Authorization")
                answer(self)
                self.end_headers()

            def log_message(self, *args):
                pass

        instance = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=instance.serve_forever, daemon=True).start()
        return instance

    other = server("other", lambda h: h.send_response(404))

    def redirect(handler):
        handler.send_response(302)
        handler.send_header("Location", f"http://127.0.0.1:{other.server_address[1]}/x.git/info/refs?service=git-upload-pack")

    first = server("first", redirect)
    monkeypatch.setenv("DEEP_TOKEN", "secret")
    monkeypatch.setenv("DEEP_TOKEN_HOST", "127.0.0.1")
    with pytest.raises(Exception):
        get_remote_client(f"http://127.0.0.1:{first.server_address[1]}/x.git").ls_remote()
    assert seen["first"] and "other" in seen and seen["other"] is None
