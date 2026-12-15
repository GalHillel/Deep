"""
deep.core.identity
~~~~~~~~~~~~~~~~~~

Who commits are attributed to.
"""

from __future__ import annotations

import os
import re
import sys
import time
from pathlib import Path
from typing import Dict, Tuple

from deep.core.config import Config

DEFAULT_NAME = "Deep User"
DEFAULT_EMAIL = "user@deep"


def _git_identity() -> Dict[str, str]:
    """``user.name`` and ``user.email`` from the global Git configuration."""
    found: Dict[str, str] = {}
    xdg = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    for path in (Path(xdg) / "git" / "config", Path.home() / ".gitconfig"):
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        section = ""
        for line in text.splitlines():
            header = re.match(r"\s*\[([^\]]+)\]", line)
            if header:
                section = header.group(1).strip().lower()
                continue
            option = re.match(r"\s*(name|email)\s*=\s*(.*?)\s*$", line, re.IGNORECASE)
            if option and section == "user":
                found[option.group(1).lower()] = option.group(2).strip('"')
    return found


def _clean(value: str) -> str:
    """Characters that would break the commit header are dropped."""
    return re.sub(r"[<>\r\n\x00]", "", value).strip()


def author_identity(repo_root: Path, *, warn: bool = False) -> Tuple[str, str]:
    """Name and email for new commits.

    Order: ``DEEP_AUTHOR_NAME``/``DEEP_AUTHOR_EMAIL``, the repository's and
    then the user's Deep configuration, the global Git configuration.
    """
    config = Config(repo_root)
    name = os.environ.get("DEEP_AUTHOR_NAME") or config.get("user.name")
    email = os.environ.get("DEEP_AUTHOR_EMAIL") or config.get("user.email")
    if not name or not email:
        git = _git_identity()
        name = name or git.get("name")
        email = email or git.get("email")
    if warn and (not name or not email):
        print("Deep: warning: no author identity configured. Set it with:\n"
              '  deep config --global user.name "Your Name"\n'
              '  deep config --global user.email "you@example.com"', file=sys.stderr)
    return _clean(name or "") or DEFAULT_NAME, _clean(email or "") or DEFAULT_EMAIL


def author_string(repo_root: Path, *, warn: bool = False) -> str:
    name, email = author_identity(repo_root, warn=warn)
    return f"{name} <{email}>"


def commit_time() -> Tuple[int, str]:
    """Timestamp and timezone for a new commit."""
    from deep.utils.utils import get_local_timezone_offset
    return (int(os.environ.get("DEEP_COMMIT_TIMESTAMP", time.time())),
            os.environ.get("DEEP_COMMIT_TIMEZONE", get_local_timezone_offset()))
