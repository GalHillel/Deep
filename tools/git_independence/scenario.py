"""Uses every part of the installed ``deep`` on a computer that has no Git.

Runs in the client container of ``check.sh``. It looks for Git first, then works
like a user: locally, with a Git server over HTTPS and SSH, through failures and
killed commands. Everything that a process starts is recorded by
``sitecustomize.py`` and, below Python, by strace.
"""
import importlib.metadata
import importlib.util
import json
import os
import random
import shutil
import signal
import subprocess
import time
import urllib.request
from pathlib import Path

WORK = Path("/work")
ENGINES = ("git", "dulwich", "pygit2", "pygit2_cffi", "gitdb", "jgit", "hgext", "mercurial")
used = set()


def deep(*args, cwd, code=0, env=None, stdin=None):
    used.add(args[0])
    done = subprocess.run(["deep", *map(str, args)], cwd=cwd, capture_output=True, text=True, encoding="utf-8",
                          env={**os.environ, **(env or {})}, input=stdin, timeout=300)
    assert done.returncode == code, f"deep {args}: exit {done.returncode}, not {code}\n{done.stdout}{done.stderr}"
    return done.stdout + done.stderr


def write(root, name, data):
    (root / name).parent.mkdir(parents=True, exist_ok=True)
    (root / name).write_bytes(data if isinstance(data, bytes) else data.encode())


def commit(root, message, **files):
    for name, data in files.items():
        write(root, name.replace("__", "."), data)
    deep("add", "-A", cwd=root)
    deep("commit", "-m", message, cwd=root)


def head(root, name="HEAD"):
    return deep("log", name, "-n", "1", cwd=root).split()[1]


def clean(root):
    changed = [line for line in deep("status", "--porcelain", cwd=root).splitlines() if "recovered" not in line]
    assert not changed, changed[:10]
    assert "healthy" in deep("fsck", cwd=root)


def no_git_here():
    print("== this computer has no Git")
    for program in ("git", "gix", "hg", "svn", "git-upload-pack", "git-remote-https"):
        assert shutil.which(program) is None, program
    found = subprocess.run(["find", "/", "-xdev", "(", "-name", "git", "-o", "-name", "git.exe", "-o", "-name", "git-*",
                            "-o", "-name", "libgit2*", "-o", "-name", "libgit*.so*", ")", "-not", "-path", "/proc/*"],
                           capture_output=True, text=True).stdout.split()
    # GitHub's SSH host keys and the like are data; nothing below is a program or a library.
    assert not [f for f in found if not f.startswith("/usr/share/")], found
    for module in ENGINES:
        assert importlib.util.find_spec(module) is None, module
    packages = sorted(f"{d.metadata['Name']} {d.version}" for d in importlib.metadata.distributions())
    print("   packages:", ", ".join(packages))
    print("   debian packages with git in the name:",
          subprocess.run("dpkg -l | awk '{print $2}' | grep -i git || echo none", shell=True, capture_output=True,
                         text=True).stdout.split())


def local_work():
    print("== local work")
    root = WORK / "local"
    root.mkdir()
    assert deep("--version", cwd=root).startswith("Deep version ")
    deep("config", "--global", "user.name", "No Git", cwd=root)
    deep("config", "--global", "user.email", "nogit@example.com", cwd=root)
    deep("init", cwd=root)
    write(root, "שלום/קובץ.txt", "שורה\n")
    write(root, "binary.bin", bytes(range(256)) * 50)
    write(root, "crlf.txt", b"a\r\nb\r\n")
    write(root, "tool.sh", "echo hi\n")
    (root / "tool.sh").chmod(0o755)
    (root / "link").symlink_to("crlf.txt")
    commit(root, "First", a__txt="1\n2\n3\n4\n5\n")
    write(root, "a.txt", "1\n2\n3\n4\nfive\n")
    assert "+five" in deep("diff", cwd=root)
    deep("stash", "push", "-m", "later", cwd=root)
    clean(root)
    deep("stash", "pop", cwd=root)
    deep("commit", "-a", "-m", "Second", cwd=root)
    deep("branch", "topic", "HEAD~1", cwd=root)
    deep("checkout", "topic", cwd=root)
    commit(root, "On topic", a__txt="one\n2\n3\n4\n5\n", t__txt="t\n")
    deep("checkout", "main", cwd=root)
    deep("merge", "topic", cwd=root)
    assert (root / "a.txt").read_text() == "one\n2\n3\n4\nfive\n"
    deep("tag", "-a", "v1", "-m", "Version 1", cwd=root)
    deep("checkout", "-b", "clash", cwd=root)
    commit(root, "Clash", a__txt="clash\n")
    deep("checkout", "main", cwd=root)
    commit(root, "Ours", a__txt="ours\n")
    assert "CONFLICT" in deep("merge", "clash", cwd=root, code=1)
    deep("merge", "--abort", cwd=root)
    deep("merge", "clash", cwd=root, code=1)
    commit(root, "Resolved", a__txt="resolved\n")
    deep("branch", "side", "v1", cwd=root)
    deep("checkout", "side", cwd=root)
    commit(root, "Side work", side__txt="side\n")
    deep("rebase", "main", cwd=root)
    side = head(root)
    deep("checkout", "main", cwd=root)
    deep("cherry-pick", side, cwd=root)
    deep("revert", "HEAD", cwd=root)
    assert not (root / "side.txt").exists()
    deep("cherry-pick", side, cwd=root)
    deep("rollback", cwd=root)
    deep("reset", "--hard", side, cwd=root)
    deep("mv", "t.txt", "moved.txt", cwd=root)
    deep("rm", "binary.bin", cwd=root)
    deep("commit", "-m", "Move and remove", cwd=root)
    for look in (["log", "--graph"], ["show", "HEAD"], ["blame", "a.txt"], ["graph"], ["search", "five"], ["ls-tree", "HEAD"],
                 ["inspect-tree", "HEAD"], ["tag"], ["branch", "-vv"], ["audit"], ["verify", "--all"], ["commit-graph", "write"],
                 ["commit-graph", "verify"], ["doctor"], ["repack"], ["gc"], ["maintenance", "--force"], ["ultra"],
                 ["debug-tree", head(root)], ["ai", "branch-name"], ["version"], ["help"], ["p2p", "list"]):
        used.add(look[0])
        done = subprocess.run(["deep", *look], cwd=root, capture_output=True, text=True, encoding="utf-8", timeout=300)
        assert done.returncode == 0 or look[0] in ("inspect-tree", "ai", "p2p"), (look, done.stdout, done.stderr)
    clean(root)
    return root


def tools_and_hooks(root):
    print("== hooks, plugins, pipelines, Studio, daemon")
    (root / ".deep" / "hooks").mkdir(exist_ok=True)
    write(root, ".deep/hooks/pre-commit.py", "print('hook')\n")
    write(root, ".deep/hooks/post-commit", "#!/bin/sh\ntouch ../hook-ran\n")
    (root / ".deep" / "hooks" / "post-commit").chmod(0o755)
    commit(root, "With hooks", h__txt="h\n")
    write(root, ".deepci.yml", "jobs:\n  - name: test\n    command: echo tested\n")
    commit(root, "Pipeline", p__txt="p\n")
    deep("pipeline", "run", cwd=root)
    write(root, "script.deep", "status\nlog -n 1\n")
    deep("batch", "script.deep", cwd=root)
    deep("sandbox", "run", "echo sandboxed", cwd=root)
    deep("issue", "create", "-t", "An issue", "-d", "text", cwd=root)
    deep("checkout", "-b", "proposal", cwd=root)
    commit(root, "Proposal", proposal__txt="p\n")
    deep("checkout", "main", cwd=root)
    deep("pr", "create", "-t", "A change", "-d", "text", "--head", "proposal", "--base", "main", cwd=root)
    deep("pr", "close", "1", cwd=root)
    deep("benchmark", "--files", "20", "--commits", "2", cwd=root)
    # A pipeline that asks for git is refused, and the refusal is an error, not a fallback.
    write(root, ".deepci.yml", "jobs:\n  - name: forbidden\n    command: git status\n")
    assert subprocess.run(["deep", "pipeline", "run"], cwd=root, capture_output=True).returncode != 0
    deep("checkout", "--", ".deepci.yml", cwd=root)

    studio = subprocess.Popen(["deep", "studio", "--port", "9555"], cwd=root, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, env={**os.environ, "BROWSER": "true"})
    used.add("studio")
    try:
        for _ in range(100):
            try:
                page = urllib.request.urlopen("http://127.0.0.1:9555/api/graph", timeout=5).read()
                break
            except OSError:
                time.sleep(0.2)
        assert json.loads(page)
    finally:
        studio.kill()
        studio.wait()
    daemon = subprocess.Popen(["deep", "daemon", "--port", "9556"], cwd=root, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL)
    used.add("daemon")
    try:
        time.sleep(2)
        deep("clone", "deep://127.0.0.1:9556", WORK / "from-daemon", cwd=WORK)
    finally:
        daemon.kill()
        daemon.wait()
    assert head(WORK / "from-daemon") == head(root)
    deep("server", "start", "--port", "9557", "--daemon-port", "9558", cwd=root)
    deep("server", "status", cwd=root)
    deep("server", "stop", cwd=root)
    for command in (["user", "list"], ["repo", "list"], ["auth", "status"], ["remote"], ["migrate"]):
        used.add(command[0])
        assert "internal error" not in subprocess.run(["deep", *command], cwd=root, capture_output=True, text=True).stderr
    deep("mirror", root, WORK / "mirror", cwd=WORK)


def remotes():
    results = {}
    for kind, url in (("https", "https://git-server/https.git"), ("ssh", "ssh://git@git-server/srv/git/ssh.git")):
        print(f"== Git server over {kind}")
        root = WORK / kind
        if kind == "https":
            deep("clone", url, root, cwd=WORK, code=1, env={"DEEP_TOKEN": ""})  # the server wants a password
        deep("clone", url, root, cwd=WORK)
        clean(root)
        assert (root / "crlf.txt").read_bytes() == b"one\r\ntwo\r\n" and (root / "random.bin").stat().st_size == 300000
        assert os.access(root / "run.sh", os.X_OK) and (root / "link").is_symlink()
        deep("ls-remote", url, cwd=root)
        commit(root, f"Made without Git over {kind}", new__txt=f"{kind}\n")
        deep("push", "-u", "origin", "main", cwd=root)
        deep("tag", "-a", "by-deep", "-m", "Tagged by Deep", cwd=root)
        deep("push", "--tags", "origin", "main", cwd=root)
        deep("checkout", "-b", "feature", cwd=root)
        commit(root, "Feature", feature__txt="f\n")
        deep("gc", cwd=root)
        deep("push", "-u", "origin", "feature", cwd=root)

        other = WORK / f"{kind}-other"
        deep("clone", url, other, cwd=WORK)
        commit(other, "From another clone", other__txt="o\n")
        deep("push", "origin", "main", cwd=other)
        deep("checkout", "main", cwd=root)
        commit(root, "Diverged", mine__txt="m\n")
        deep("push", "origin", "main", cwd=root, code=1)  # not a fast-forward
        deep("fetch", cwd=root)
        deep("pull", cwd=root)
        deep("push", "origin", "main", cwd=root)
        deep("sync", cwd=other)
        assert head(other) == head(root)
        for option in (["--depth", "1"], ["--filter", "blob:none"]):
            small = WORK / (kind + option[0])
            deep("clone", *option, url, small, cwd=WORK)
            deep("show", "HEAD", cwd=small)
            clean(small)
        results[kind] = {name: head(root, name) for name in ("main", "feature")}

    print("== failures")
    root = WORK / "ssh"
    for url in ("https://git-server/missing.git", "https://no-such-host.invalid/x.git", "ssh://git@git-server/srv/git/missing.git",
                "ssh://nobody@git-server/srv/git/ssh.git", "deep://127.0.0.1:1", "/no/such/directory"):
        deep("clone", url, WORK / "failed", cwd=WORK, code=1)
        assert not (WORK / "failed").exists(), url
    pack = next((root / ".deep").rglob("*.pack"))
    data = bytearray(pack.read_bytes())
    data[len(data) // 2] ^= 0xFF
    pack.chmod(0o644)
    good = pack.read_bytes()
    pack.write_bytes(data)
    deep("fsck", cwd=root, code=1)
    pack.write_bytes(good)
    clean(root)
    Path("/shared/client.json").write_text(json.dumps(results))


def killed_commands(root):
    print("== killed commands")
    rng = random.Random(1)
    killed = 0
    (root / "many").mkdir()
    for i in range(300):
        (root / "many" / f"{i}.txt").write_text(f"{i}\n" * 50)
    commit(root, "Many files")
    deep("branch", "few", "HEAD~1", cwd=root)
    for round_ in range(30):
        target = "few" if round_ % 2 == 0 else "main"
        process = subprocess.Popen(["deep", "checkout", target], cwd=root, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(rng.uniform(0.1, 1.2))
        process.send_signal(signal.SIGKILL)
        killed += process.wait() == -signal.SIGKILL
        clean(root)
        deep("checkout", target, cwd=root)
        assert (root / "many").exists() == (target == "main")
    print(f"   {killed} of 30 checkouts were killed, none left damage")
    assert killed >= 3
    deep("checkout", "main", cwd=root)


if __name__ == "__main__":
    WORK.mkdir(exist_ok=True)
    no_git_here()
    project = local_work()
    tools_and_hooks(project)
    remotes()
    killed_commands(project)
    print("== commands used:", " ".join(sorted(used)))
