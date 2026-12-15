"""
deep.network.auth
~~~~~~~~~~~~~~~~~

Credentials for HTTPS remotes. SSH authentication is left to ``ssh``.

Tokens come from the environment and belong to a host: a GitHub token is only
ever sent to GitHub. Nothing is sent over plain HTTP, except to this machine.
"""

from __future__ import annotations

import base64
import os
from typing import Optional
from urllib.parse import unquote, urlsplit
from urllib.request import Request

_HOST_TOKENS = {
    "github.com": ("GH_TOKEN", "GITHUB_TOKEN"),
    "gitlab.com": ("GL_TOKEN", "GITLAB_TOKEN"),
}
_LOOPBACK = ("localhost", "127.0.0.1", "::1")


def get_auth_token(host: str = "github.com") -> Optional[str]:
    """Token for ``host`` from the environment.

    ``DEEP_TOKEN`` takes precedence. It is meant for the host named by
    ``DEEP_TOKEN_HOST``, by default github.com.
    """
    host = host.lower()
    if host == os.environ.get("DEEP_TOKEN_HOST", "github.com").lower() and os.environ.get("DEEP_TOKEN"):
        return os.environ["DEEP_TOKEN"]
    for name in _HOST_TOKENS.get(host, ()):
        if os.environ.get(name):
            return os.environ[name]
    return None


def basic_auth_header(username: str, password: str) -> str:
    """Value of an HTTP Basic ``Authorization`` header."""
    return "Basic " + base64.b64encode(f"{username}:{password}".encode("utf-8")).decode("ascii")


def apply_auth_to_request(req: Request, url: str, token: Optional[str] = None) -> Request:
    """Add credentials for ``url``: from the URL, ``token`` or the environment."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" and host not in _LOOPBACK:
        return req
    if parts.password:
        user, secret = unquote(parts.username or ""), unquote(parts.password)
    else:
        user, secret = unquote(parts.username or "x-access-token"), token or get_auth_token(host)
    if secret:
        req.add_unredirected_header("Authorization", basic_auth_header(user, secret))
    return req


def sanitize_url_for_logging(url: str) -> str:
    """The URL with its password or token replaced by ``***``."""
    if "://" not in url or "@" not in url:
        return url
    scheme, rest = url.split("://", 1)
    netloc, slash, path = rest.partition("/")
    if "@" not in netloc:
        return url
    creds, host = netloc.rsplit("@", 1)
    if scheme.startswith("http"):
        user, colon, _ = creds.partition(":")
        creds = f"{user}:***" if colon else "***"
    return f"{scheme}://{creds}@{host}{slash}{path}"
