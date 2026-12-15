"""
deep.commands.ls_remote_cmd
~~~~~~~~~~~~~~~~~~~~~~~~~~~
``deep ls-remote <remote>`` command implementation.
"""

from __future__ import annotations

import sys

from deep.core.config import Config
from deep.core.errors import DeepCLIException, DeepError
from deep.core.repository import find_repo
from deep.network.client import get_remote_client
from deep.network.remote import resolve_remote


def run(args) -> None:
    """Execute the ``ls-remote`` command."""
    try:
        config = Config(find_repo())
    except FileNotFoundError:
        config = Config()  # a URL works anywhere
    try:
        client = get_remote_client(resolve_remote(config, args.url)[1])
        try:
            refs = client.ls_remote()
        finally:
            client.disconnect()
    except (DeepError, OSError, ValueError) as exc:
        print(f"Deep: error: ls-remote failed: {exc}", file=sys.stderr)
        raise DeepCLIException(1)
    if not refs:
        print("(empty repository)", file=sys.stderr)
    for name in sorted(refs):
        print(f"{refs[name]}\t{name}")
