"""
deep.commands.repo_cmd
~~~~~~~~~~~~~~~~~~~~~~
Deep ``repo`` command: the repositories below ``repos/`` that a daemon serves.
"""

from __future__ import annotations

import sys
from pathlib import Path

from deep.core.access import AccessManager
from deep.core.constants import DEEP_DIR
from deep.core.errors import DeepCLIException
from deep.core.repository import find_repo
from deep.platform.platform import PlatformManager
from deep.utils.logger import shutdown_logging

#: Names the command line accepts for the roles of ``deep.core.access``.
ROLES = {"admin": "owner", "owner": "owner", "maintainer": "maintainer", "write": "contributor",
         "contributor": "contributor", "read": "viewer", "viewer": "viewer"}


def _fail(message: str) -> DeepCLIException:
    print(f"Deep: error: {message}", file=sys.stderr)
    return DeepCLIException(1)


def run(args) -> None:
    """Execute the ``repo`` command."""
    try:
        server_root = find_repo()
    except FileNotFoundError:
        server_root = Path.cwd()
    manager = PlatformManager(server_root)
    action = args.repo_command
    try:
        if action == "create":
            print(f"Repository '{args.name}' created at {manager.create_repo(args.name)}")
        elif action == "delete":
            path = manager.get_repo_path(args.name)
            if not args.yes:
                if not sys.stdin.isatty():
                    raise ValueError(f"this deletes {path} with its history for good. Add --yes to confirm")
                if input(f"Delete {path} with its history for good? [y/N] ").strip().lower() not in ("y", "yes"):
                    print("Nothing deleted.")
                    return
            shutdown_logging()  # Windows does not delete a log that is open
            manager.delete_repo(args.name)
            print(f"Repository '{args.name}' deleted.")
        elif action == "list":
            names = manager.list_repos()
            print(f"Repositories in {manager.repos_dir}:" if names else f"No repositories in {manager.repos_dir}.")
            for name in names:
                print(f"  - {name}")
        elif action == "permit":
            if not args.user or not args.role:
                raise ValueError("'--user' and '--role' are required for 'repo permit'")
            role = ROLES.get(args.role.lower())
            if role is None:
                raise ValueError(f"unknown role '{args.role}'. Use admin, write or read")
            root = manager.get_repo_path(args.name) if args.name else server_root
            if not (root / DEEP_DIR).is_dir():
                raise ValueError(f"no Deep repository at {root}")
            AccessManager(root / DEEP_DIR).set_permission(args.user, role)
            print(f"Permission set: {args.user} is now a {role} of {root.name}.")
    except (ValueError, OSError) as exc:
        raise _fail(str(exc))
