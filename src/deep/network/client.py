"""
deep.network.client
~~~~~~~~~~~~~~~~~~~

Choosing a client for a remote, and the client for Deep's own daemon.

All clients offer ``ls_remote``, ``clone``, ``fetch`` and ``push``.
"""

from __future__ import annotations

import io
import os
import re
import socket
from pathlib import Path
from typing import Iterable, List, Optional, Set, Tuple

from deep.core.errors import DeepError
from deep.network.local import GitDirClient, LocalClient, find_git_dir, mark_shallow
from deep.network.negotiation import objects_to_send, recent_commits
from deep.network.protocol import BAND_DATA, BAND_ERROR, BAND_PROGRESS, PktLineStream, SidebandStream
from deep.network.smart_protocol import RemoteRefs, SmartTransportClient
from deep.network.transport import is_local_path, local_path
from deep.storage import odb
from deep.storage.pack import create_pack, unpack

DEFAULT_DAEMON_PORT = 8888
#: Object IDs per request; a packet holds at most 64 KiB.
_BATCH = 500


class DeepRemoteError(DeepError):
    """A Deep daemon refused a request or answered unexpectedly."""


class RemoteClient:
    """Client for ``deep daemon``: ``deep://host[:port][/repository]``."""

    def __init__(self, url: str, auth_token: Optional[str] = None):
        self.url = url
        self.host, self.port, self.repo_name = self._parse_url(url)
        self.auth_token = auth_token
        self.sock: Optional[socket.socket] = None
        self.server_caps: Set[str] = set()

    @staticmethod
    def _parse_url(url: str) -> Tuple[str, int, Optional[str]]:
        address, _, repo = url[7:].partition("/") if url.startswith("deep://") else url.partition("/")
        host, _, port = address.partition(":")
        return host, int(port or DEFAULT_DAEMON_PORT), repo or None

    def connect(self) -> None:
        """Connect, read the greeting, then select the repository and log in."""
        if self.sock:
            return
        self.sock = socket.create_connection((self.host, self.port), timeout=60)
        self.reader = self.sock.makefile("rb")
        self.writer = self.sock.makefile("wb")
        self.stream = PktLineStream(self.reader, self.writer)
        try:
            banner = self.stream.read_pkt()
            if not banner or b"deep v1" not in banner:
                raise DeepRemoteError(f"{self.host}:{self.port} is not a Deep daemon")
            caps = self.stream.read_pkt() or b""
            self.server_caps = set(caps.decode("ascii", errors="replace").partition("capabilities: ")[2].split())
            self.stream.read_pkt()
            if self.repo_name:
                self._command(f"select {self.repo_name}")
                self.stream.read_pkt()
            if self.auth_token:
                self._command(f"auth {self.auth_token}")
                self.stream.read_pkt()
        except BaseException:
            self.disconnect()
            raise

    def _command(self, line: str) -> str:
        """Send a command and return its "ok ..." answer."""
        self.stream.write(line.encode("utf-8"))
        return self._expect_ok()

    def _expect_ok(self) -> str:
        answer = (self.stream.read_pkt() or b"").decode("utf-8", errors="replace")
        if not answer.startswith("ok "):
            raise DeepRemoteError(answer.partition("error ")[2] or f"Unexpected answer from daemon: {answer!r}")
        return answer

    def disconnect(self) -> None:
        if self.sock:
            for part in (self.writer, self.reader, self.sock):
                try:
                    part.close()
                except OSError:
                    pass
            self.sock = None

    def ls_remote(self) -> RemoteRefs:
        self.connect()
        self.stream.write(b"ls-refs")
        refs = RemoteRefs()
        for pkt in self.stream.read_until_flush():
            sha, _, name = pkt.decode("utf-8").strip().partition(" ")
            refs[name] = odb.check_sha(sha)
        return refs

    ls_refs = ls_remote

    def clone(self, objects_dir: Path, depth: Optional[int] = None, filter_spec: Optional[str] = None,
              shallow_since: Optional[int] = None) -> Tuple[RemoteRefs, Optional[str]]:
        try:
            refs = self.ls_remote()
            self.fetch(objects_dir, sorted(set(refs.values())), [], depth, filter_spec, shallow_since)
            return refs, refs.default_branch()
        finally:
            self.disconnect()

    def fetch(self, objects_dir: Path, want_shas: Optional[Iterable[str]] = None,
              have_shas: Optional[Iterable[str]] = None, depth: Optional[int] = None,
              filter_spec: Optional[str] = None, shallow_since: Optional[int] = None) -> int:
        self.connect()
        if want_shas is None:
            want_shas = set(self.ls_remote().values())
        wants = [want_shas] if isinstance(want_shas, str) else [s for s in want_shas if s != odb.NULL_SHA]
        haves = recent_commits(objects_dir.parent) if have_shas is None else list(have_shas)
        count = 0
        for i in range(0, len(wants), _BATCH):
            options = []
            if haves and depth is None and shallow_since is None:
                options.append(f"--have {','.join(haves[:_BATCH])}")
            if depth is not None:
                options.append(f"--depth {depth}")
            if shallow_since is not None:
                options.append(f"--shallow-since {shallow_since}")
            if filter_spec is not None:
                options.append(f"--filter {filter_spec}")
            count += self._fetch_batch(objects_dir, wants[i:i + _BATCH], options)
        if depth is not None or shallow_since is not None:
            mark_shallow(objects_dir, wants)
        return count

    def _fetch_batch(self, objects_dir: Path, wants: List[str], options: List[str]) -> int:
        self.stream.write(" ".join([f"fetch {','.join(wants)}", *options, "--sideband"]).encode("utf-8"))
        frames = SidebandStream(self.reader, self.writer)
        data = io.BytesIO()
        size: Optional[int] = None
        while size is None or data.tell() < size:
            frame = frames.read_frame()
            if not frame:
                raise DeepRemoteError("The daemon closed the connection during the transfer")
            band, payload = frame
            if band == BAND_PROGRESS:
                print(f"remote: {payload.decode('utf-8', errors='replace')}")
            elif band == BAND_ERROR:
                raise DeepRemoteError(payload.decode("utf-8", errors="replace"))
            elif band == BAND_DATA:
                if size is None:
                    size = int(payload.partition(b"packfile ")[2])
                else:
                    data.write(payload)
        return unpack(data.getvalue(), objects_dir)

    def push(self, objects_dir: Path, ref: str, old_sha: str, new_sha: str) -> str:
        self.connect()
        shas = objects_to_send(objects_dir, [new_sha], self.ls_remote().values())
        pack_data = create_pack(objects_dir, shas)
        self.stream.write(f"push {ref} {old_sha} {new_sha}".encode("utf-8"))
        self.stream.write(f"packfile {len(pack_data)}".encode("ascii"))
        self.sock.sendall(pack_data)
        return self._expect_ok()


def is_daemon_url(url: str) -> bool:
    """Whether *url* is ``deep://host/...`` or ``host:port``."""
    return url.startswith("deep://") or bool(re.match(r"^[^@/:]+:\d+(/|$)", url)) and "://" not in url


def daemon_host(url: str) -> str:
    """The host of a daemon URL; every name of this computer is ``localhost``."""
    host = RemoteClient._parse_url(url)[0].lower()
    return "localhost" if host in ("", "127.0.0.1") else host


def stored_daemon_token(url: str) -> Optional[str]:
    """The token of ``deep auth login``, if it was stored for the host of *url*."""
    from deep.core.config import Config
    config = Config()
    if daemon_host(url) != (config.get("auth.host") or "localhost"):
        return None
    return config.get("auth.token") or None


def get_remote_client(url: str, auth_token: Optional[str] = None):
    """Return the client that fits a remote URL or path.

    ``auth_token`` overrides the credentials from the environment (see
    :mod:`deep.network.auth`) and, for a daemon, those of ``deep auth login``.
    """
    if is_local_path(url):
        path = Path(local_path(url))
        if not (path / ".deep").is_dir():
            git_dir = find_git_dir(path)
            if git_dir is not None:
                return GitDirClient(git_dir)
        return LocalClient(url)
    if is_daemon_url(url):
        if auth_token is None:
            auth_token = os.environ.get("DEEP_DAEMON_TOKEN") or stored_daemon_token(url)
        return RemoteClient(url, auth_token=auth_token)
    return SmartTransportClient(url, token=auth_token)
