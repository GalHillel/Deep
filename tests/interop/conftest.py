"""Real Git, used as the reference that Deep is compared with."""

import http.server
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest

GIT = shutil.which("git")


def pytest_collection_modifyitems(items):
    if GIT is None:
        for item in items:
            if "interop" in str(item.fspath):
                item.add_marker(pytest.mark.skip(reason="git is not installed"))


ENV = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1",
       "GIT_AUTHOR_NAME": "Git User", "GIT_AUTHOR_EMAIL": "git@example.com",
       "GIT_COMMITTER_NAME": "Git User", "GIT_COMMITTER_EMAIL": "git@example.com",
       "PYTHONUTF8": "1", "GIT_TERMINAL_PROMPT": "0"}


def git(cwd, *args, ok=True, **kwargs):
    result = subprocess.run([GIT, "-c", "core.autocrlf=false", "-c", "init.defaultBranch=main",
                             "-c", "protocol.file.allow=always", *args],
                            cwd=cwd, env=ENV, capture_output=True, text=True, encoding="utf-8", **kwargs)
    if ok:
        assert result.returncode == 0, f"git {args}: {result.stderr}"
    return result.stdout.strip() if ok else result


def deep(cwd, *args, ok=True, env=None):
    result = subprocess.run([sys.executable, "-m", "deep.cli.main", *args], cwd=cwd, env={**ENV, **(env or {})},
                            capture_output=True, text=True, encoding="utf-8")
    if ok:
        assert result.returncode == 0, f"deep {args}: {result.stdout}{result.stderr}"
    return result.stdout.strip() if ok else result


class _Backend(http.server.BaseHTTPRequestHandler):
    """Runs ``git http-backend``, the server side of smart HTTP."""

    def _serve(self):
        path, _, query = self.path.partition("?")
        self.server.requests = getattr(self.server, "requests", 0) + 1
        if self.server.token and self.headers.get("Authorization") != self.server.token:
            self.send_response(401)
            self.end_headers()
            return
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        env = {**ENV, "GIT_PROJECT_ROOT": str(self.server.root), "GIT_HTTP_EXPORT_ALL": "1", "PATH_INFO": path,
               "QUERY_STRING": query, "REQUEST_METHOD": self.command, "REMOTE_USER": "tester",
               "CONTENT_TYPE": self.headers.get("Content-Type", ""), "CONTENT_LENGTH": str(len(body))}
        out = subprocess.run([GIT, "http-backend"], input=body, env=env, capture_output=True).stdout
        head, _, data = out.partition(b"\r\n\r\n")
        headers = [line.split(": ", 1) for line in head.decode().split("\r\n") if line]
        self.send_response(next((int(v.split()[0]) for k, v in headers if k == "Status"), 200))
        for key, value in headers:
            if key != "Status":
                self.send_header(key, value)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_GET = do_POST = _serve

    def log_message(self, *args):
        pass


class Remote:
    """A bare Git repository, reachable over HTTP, "SSH" and as a directory."""

    def __init__(self, root: Path, port: int, server):
        self.bare = root / "remote.git"
        self.server = server
        git(root, "init", "--bare", str(self.bare))
        for option in ("http.receivepack", "uploadpack.allowFilter", "uploadpack.allowAnySHA1InWant"):
            git(self.bare, "config", option, "true")
        self.http = f"http://127.0.0.1:{port}/remote.git"
        self.ssh = f"tester@host:{self.bare.as_posix()}"

    def refs(self):
        out = git(self.bare, "for-each-ref", "--format=%(refname) %(objectname)")
        return dict(line.split() for line in out.splitlines())


@pytest.fixture
def remote(tmp_path, monkeypatch):
    root = tmp_path / "server"
    root.mkdir()
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Backend)
    server.root, server.token = root, None
    threading.Thread(target=server.serve_forever, daemon=True).start()
    # Stands in for ssh: drops the host and runs the command here.
    fake = tmp_path / "fake_ssh.py"
    fake.write_text("import shlex, subprocess, sys\n"
                    "command = shlex.split(sys.argv[-1])\n"
                    "sys.exit(subprocess.call(['git', command[0][4:], *command[1:]]))\n")
    monkeypatch.setitem(ENV, "DEEP_SSH_COMMAND",
                        f'"{Path(sys.executable).as_posix()}" "{fake.as_posix()}"')
    yield Remote(root, server.server_address[1], server)
    server.shutdown()
    server.server_close()
