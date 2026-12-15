"""
deep.commands.auth_cmd
~~~~~~~~~~~~~~~~~~~~~~
Deep ``auth`` command: the access token for Deep daemons.

``deep user create`` on the serving side makes the token. It is kept in the
global configuration together with the host it is for, and sent to no other.
"""

from __future__ import annotations

import getpass
import sys
from typing import Optional

from deep.core.config import Config
from deep.core.constants import DEEP_DIR
from deep.core.errors import DeepCLIException
from deep.core.repository import find_repo
from deep.core.user import User, UserManager
from deep.utils.ux import print_error, print_info, print_success


def _local_user(token: str) -> Optional[User]:
    """The user *token* belongs to, if this repository is the one that made it."""
    try:
        dg_dir = find_repo() / DEEP_DIR
    except FileNotFoundError:
        return None
    return UserManager(dg_dir).authenticate_token(token)


def _default_host() -> str:
    """The daemon that ``origin`` names, otherwise this computer."""
    from deep.network.client import daemon_host, is_daemon_url
    try:
        url = Config(find_repo()).get("remote.origin.url") or ""
    except FileNotFoundError:
        url = ""
    return daemon_host(url) if is_daemon_url(url) else "localhost"


def run(args) -> None:
    """Execute the ``auth`` command."""
    config = Config()
    action = args.auth_command

    if action == "login":
        token = args.token
        if not token:
            if not sys.stdin.isatty():
                print_error("No token provided and terminal is not interactive.")
                raise DeepCLIException(1)
            try:
                token = getpass.getpass("Token: ").strip()
            except (EOFError, KeyboardInterrupt):
                raise DeepCLIException(1)
        if not token or token.split() != [token]:
            print_error("Not a valid token.")
            raise DeepCLIException(1)
        from deep.network.client import daemon_host
        host = daemon_host(args.host) if args.host else _default_host()
        config.set_global("auth.host", host)
        config.set_global("auth.token", token)
        user = _local_user(token)
        print_success(f"Logged in as {user.username}." if user else
                      "Token saved. The daemon checks it when you connect.")
        print_info(f"The token is sent to {host} only. Use --host for another server.")
        return

    token = config.get("auth.token")
    if action == "logout":
        if token:
            config.set_global("auth.token", "")
            print_success("Successfully logged out.")
        else:
            print_info("You are not currently logged in.")
    elif action == "status":
        if not token:
            print("You are not logged in. Run 'deep auth login' to authenticate.")
            return
        user = _local_user(token)
        print(f"Host:  {config.get('auth.host') or 'localhost'}")
        print(f"Token: {'*' * 12}{token[-4:] if len(token) > 8 else ''}")
        print(f"User of this repository: {user.username} <{user.email or 'no email'}>" if user else
              "The token is not from this repository; the daemon you connect to checks it.")
    elif action == "token":
        if not token:
            print_error("No authentication token found. Please log in first.")
            raise DeepCLIException(1)
        print(token)
