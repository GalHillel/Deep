"""
deep.network.transport
~~~~~~~~~~~~~~~~~~~~~~

How bytes get to a Git server: over HTTPS with :mod:`urllib`, or through the
system's ``ssh`` program. The protocol itself is in
:mod:`deep.network.smart_protocol`.

URL formats::

    https://host/user/repo.git
    ssh://[user@]host[:port]/path
    [user@]host:path
    file:///path, or a plain path
"""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
from pathlib import Path
from typing import BinaryIO, Optional, Tuple
from urllib.error import HTTPError, URLError
from urllib.parse import unquote, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener, url2pathname

from deep import __version__
from deep.core.errors import DeepError
from deep.network.auth import apply_auth_to_request, sanitize_url_for_logging
from deep.utils.logger import get_logger

logger = get_logger("deep.network.transport")

#: Servers pick the protocol by this prefix.
USER_AGENT = f"git/2.0 (deep-vcs {__version__})"
CONNECT_TIMEOUT = 60
TRANSFER_TIMEOUT = 300


class TransportError(DeepError):
    """The remote could not be reached or refused the request."""


class AuthenticationError(TransportError):
    """The remote wants credentials, or rejected the ones it got."""


def is_local_path(url: str) -> bool:
    """Whether ``url`` names a directory on this machine."""
    return bool(url.startswith(("file://", "/", "\\\\", "./", "../", ".\\", "..\\", "~"))
                or re.match(r"^[A-Za-z]:[\\/]", url)
                or ("://" not in url and os.path.isdir(url)))


def local_path(url: str) -> str:
    """Directory meant by a path or a ``file://`` URL."""
    if url.startswith("file://"):
        parts = urlsplit(url)
        path = url2pathname(parts.path)
        return f"\\\\{parts.netloc}{path}" if parts.netloc not in ("", "localhost") else path
    return os.path.expanduser(url)


def parse_git_url(url: str) -> Tuple[str, str, str, str]:
    """Split a remote URL into ``(transport, host, port, path)``.

    The transport is ``https``, ``http``, ``ssh`` or ``file``; an SSH host
    includes the user.
    """
    if is_local_path(url):
        return "file", "", "", local_path(url)
    if "://" in url:
        parts = urlsplit(url)
        if parts.scheme not in ("https", "http", "ssh") or not parts.hostname or not parts.path:
            raise TransportError(f"Cannot parse remote URL: {sanitize_url_for_logging(url)}")
        host = parts.hostname
        if parts.scheme == "ssh" and parts.username:
            host = f"{unquote(parts.username)}@{host}"
        return parts.scheme, host, str(parts.port or ""), parts.path
    m = re.match(r"^((?:[^@/:]+@)?[^@/:]+):(.+)$", url)
    if m:
        return "ssh", m.group(1), "", "/" + m.group(2).lstrip("/")
    raise TransportError(
        f"Cannot parse remote URL: {url} (expected https://host/path, user@host:path or a directory)")


# ── SSH ──────────────────────────────────────────────────────────────

def _ssh_command() -> list:
    """The ssh program, from ``DEEP_SSH_COMMAND`` or the system."""
    custom = os.environ.get("DEEP_SSH_COMMAND")
    if custom:
        return shlex.split(custom)
    if os.name == "nt":
        # The one that belongs to Windows. PATH may list the copy of another program first.
        system = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "OpenSSH" / "ssh.exe"
        if system.is_file():
            return [str(system)]
    return ["ssh"]


class SSHTransport:
    """A service running on the remote, connected to our pipes."""

    def __init__(self, url: str):
        self.url = url
        kind, self.host, self.port, self.path = parse_git_url(url)
        if kind != "ssh":
            raise TransportError(f"Not an SSH URL: {url}")
        if self.host.startswith("-"):
            raise TransportError(f"Refusing suspicious host name: {self.host}")
        if "://" not in url:
            self.path = url.split(":", 1)[1]  # relative to the home directory
        elif self.path.startswith("/~"):
            self.path = self.path[1:]
        self._proc: Optional[subprocess.Popen] = None
        self.stdin: Optional[BinaryIO] = None
        self.stdout: Optional[BinaryIO] = None

    def connect(self, service: str) -> None:
        """Start ``git-upload-pack`` or ``git-receive-pack`` on the remote."""
        command = _ssh_command()
        if self.port:
            command += ["-p", self.port]
        if not sys.stdin or not sys.stdin.isatty():
            command += ["-o", "BatchMode=yes"]  # fail instead of waiting for a password
        command += [self.host, f"{service} {shlex.quote(self.path)}"]
        logger.debug("SSH: %s", " ".join(command))
        try:
            # ssh writes its own errors to our stderr.
            self._proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        except OSError as exc:
            raise TransportError(f"Could not run ssh: {exc}") from None
        self.stdin, self.stdout = self._proc.stdin, self._proc.stdout

    def close(self) -> None:
        if self._proc is None:
            return
        try:
            try:
                self.stdin.close()
            except OSError:
                pass
            self.stdout.close()
            self._proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self._proc.kill()
            self._proc.wait()
        finally:
            self._proc = None

    def __enter__(self) -> "SSHTransport":
        return self

    def __exit__(self, *exc) -> None:
        self.close()


# ── HTTPS ────────────────────────────────────────────────────────────

class _SafeRedirects(HTTPRedirectHandler):
    """Follow redirects, but never from HTTPS to an unencrypted page."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if req.full_url.startswith("https:") and not newurl.startswith("https:"):
            raise TransportError(f"Refusing insecure redirect to {sanitize_url_for_logging(newurl)}")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_opener = build_opener(_SafeRedirects)


class HTTPSTransport:
    """Git's "smart HTTP": one GET to list references, one POST per request."""

    def __init__(self, url: str, token: Optional[str] = None):
        self.url = url.rstrip("/")
        self.token = token

    def _open(self, path: str, timeout: int, data: Optional[bytes] = None, **headers: str):
        parts = urlsplit(self.url)
        bare = urlunsplit(parts._replace(netloc=parts.netloc.rsplit("@", 1)[-1]))
        req = Request(bare + path, data=data, headers={"User-Agent": USER_AGENT, **{
            name.replace("_", "-"): value for name, value in headers.items()}})
        apply_auth_to_request(req, self.url, self.token)
        logger.debug("HTTP %s %s", req.get_method(), req.full_url)
        try:
            return _opener.open(req, timeout=timeout)
        except HTTPError as exc:
            if exc.code in (401, 403):
                raise AuthenticationError(
                    f"{parts.hostname} denied access (HTTP {exc.code}). Set GH_TOKEN or DEEP_TOKEN to a token "
                    "that may access this repository, or use an SSH URL.") from None
            if exc.code == 404:
                raise TransportError(
                    f"Repository not found, or not accessible to you: {sanitize_url_for_logging(self.url)}") from None
            detail = exc.read(300).decode("utf-8", errors="replace").strip()
            raise TransportError(f"HTTP error {exc.code}: {detail or exc.reason}") from None
        except URLError as exc:
            raise TransportError(f"Network error: {exc.reason}") from None
        except (TimeoutError, ConnectionError) as exc:
            raise TransportError(f"Network error: {exc}") from None

    def get_refs(self, service: str) -> bytes:
        """Reference advertisement of a service."""
        suffix = f"/info/refs?service={service}"
        with self._open(suffix, CONNECT_TIMEOUT) as resp:
            if resp.headers.get("Content-Type", "").split(";")[0] != f"application/x-{service}-advertisement":
                raise TransportError(f"Not a Git repository: {sanitize_url_for_logging(self.url)}")
            final = resp.geturl()
            if final.endswith(suffix) and urlsplit(final).hostname == urlsplit(self.url).hostname:
                # Follow a renamed repository, keeping the credentials in the URL.
                old, new = urlsplit(self.url), urlsplit(final[:-len(suffix)])
                self.url = urlunsplit(old._replace(scheme=new.scheme, path=new.path))
            return resp.read()

    def post_service(self, service: str, data: bytes) -> BinaryIO:
        """Send a request to a service and return the response stream."""
        return self._open(f"/{service}", TRANSFER_TIMEOUT, data,
                          Content_Type=f"application/x-{service}-request",
                          Accept=f"application/x-{service}-result")
