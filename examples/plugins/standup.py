"""``deep standup [count]``: the latest commits as a list for a status update."""

from pathlib import Path

from deep.core.refs import log_history
from deep.core.repository import DEEP_DIR, find_repo
from deep.storage.objects import read_object


def standup(args):
    dg_dir = Path(find_repo()) / DEEP_DIR
    count = int(args[0]) if args else 5
    for sha in log_history(dg_dir, max_count=count):
        commit = read_object(dg_dir / "objects", sha)
        print("-", commit.message.splitlines()[0])


def announce(repo_root, sha, message):
    print(f"Ready for standup: {message.splitlines()[0]}")


def register(manager):
    manager.register_command("standup", standup)
    manager.register_hook("post-commit", announce)
