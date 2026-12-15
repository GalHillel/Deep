"""
deep.network.smart_protocol
~~~~~~~~~~~~~~~~~~~~~~~~~~~

Client side of Git's smart protocol (version 0), over HTTPS and SSH.

Fetching
    The server lists its references. We say which commits we want, which ones
    we have, and "done"; it answers with a packfile of the difference.

Pushing
    The server lists its references. We send "old new ref" and a packfile with
    everything the new commit needs that the server does not have.
"""

from __future__ import annotations

import contextlib
import io
import mmap
import sys
import tempfile
from pathlib import Path
from typing import BinaryIO, Dict, Iterable, Iterator, List, Optional, Set, Tuple

from deep import __version__
from deep.core.errors import ProtocolError
from deep.network.negotiation import objects_to_send, recent_commits, update_shallow
from deep.network.pkt_line import read_pkt_line, write_flush, write_pkt_line
from deep.network.transport import HTTPSTransport, SSHTransport, TransportError, parse_git_url
from deep.objects.packfile import unpack_to_store, write_pack
from deep.storage import odb
from deep.storage.objects import read_shallow

AGENT = f"agent=deep-vcs/{__version__}"


class RemoteRefs(Dict[str, str]):
    """References of a remote, by full name.

    Attributes:
        head_ref: The branch HEAD points to, if the server says so.
        capabilities: What the server supports.
    """

    def __init__(self, *args) -> None:
        super().__init__(*args)
        self.head_ref: Optional[str] = None
        self.capabilities: Set[str] = set()

    def to_clone(self) -> Set[str]:
        """IDs behind HEAD, branches and tags.

        Servers list more: GitHub has ``refs/pull/...`` for every pull request.
        """
        return {sha for name, sha in self.items()
                if name == "HEAD" or name.startswith(("refs/heads/", "refs/tags/"))}

    def default_branch(self) -> Optional[str]:
        """Full name of the branch to check out after a clone."""
        if self.head_ref:
            return self.head_ref
        heads = [r for r in self if r.startswith("refs/heads/")]
        same = [r for r in heads if self[r] == self.get("HEAD")]
        for names in (same, heads):
            for preferred in ("refs/heads/main", "refs/heads/master"):
                if preferred in names:
                    return preferred
            if names:
                return names[0]
        return None


def _read_refs(stream: BinaryIO) -> RemoteRefs:
    refs = RemoteRefs()
    first = True
    while True:
        line = read_pkt_line(stream)
        if line is None:
            return refs
        if line.startswith(b"ERR "):
            raise ProtocolError(line[4:].decode("utf-8", errors="replace").strip())
        if first:
            line, _, caps = line.partition(b"\0")
            refs.capabilities = set(caps.decode("utf-8", errors="replace").split())
            refs.head_ref = next((c[len("symref=HEAD:"):] for c in refs.capabilities
                                  if c.startswith("symref=HEAD:")), None)
            first = False
        sha, _, name = line.rstrip(b"\n").decode("utf-8", errors="surrogateescape").partition(" ")
        if sha == odb.NULL_SHA or name.endswith("^{}") or name == ".have":
            continue  # empty repository, peeled tag, object of a fork
        refs[name] = odb.check_sha(sha)


def parse_ref_advertisement(data: bytes) -> Tuple[RemoteRefs, Set[str]]:
    """Parse the body of ``/info/refs``; return references and capabilities."""
    stream = io.BytesIO(data)
    line = read_pkt_line(stream)
    if line is not None and line.startswith(b"# service="):
        if read_pkt_line(stream) is not None:
            raise ProtocolError("Malformed reference advertisement")
    else:
        stream.seek(0)
    refs = _read_refs(stream)
    return refs, refs.capabilities


class _Session:
    """One conversation with a service, over either transport."""

    def __init__(self, url: str, token: Optional[str], service: str):
        self.service = service
        self._ssh: Optional[SSHTransport] = None
        self._http: Optional[HTTPSTransport] = None
        self._asked = False
        if parse_git_url(url)[0] == "ssh":
            self._ssh = SSHTransport(url)
            self._ssh.connect(service)
            try:
                self.refs = _read_refs(self._ssh.stdout)
            except EOFError:
                self._ssh.close()
                raise TransportError(
                    f"{self._ssh.host} closed the connection. Check that the repository exists "
                    "and that your SSH key may access it.") from None
            except BaseException:
                self._ssh.close()
                raise
        else:
            self._http = HTTPSTransport(url, token=token)
            self.refs = parse_ref_advertisement(self._http.get_refs(service))[0]

    def request(self, body: bytes) -> BinaryIO:
        """Send a complete request and return the response stream."""
        self._asked = True
        if self._http is not None:
            return self._http.post_service(self.service, body)
        assert self._ssh is not None
        self._ssh.stdin.write(body)
        self._ssh.stdin.flush()
        return self._ssh.stdout

    def close(self) -> None:
        if self._ssh is not None:
            if not self._asked:  # tell the server that we are done
                with contextlib.suppress(OSError):
                    write_flush(self._ssh.stdin)
            self._ssh.close()

    def __enter__(self) -> "_Session":
        return self

    def __exit__(self, *exc) -> None:
        self.close()


def _read_sideband(stream: BinaryIO) -> Iterator[bytes]:
    """Data of channel 1; channel 2 goes to the user, channel 3 is an error."""
    while True:
        try:
            pkt = read_pkt_line(stream)
        except EOFError:
            return
        if pkt is None:
            return
        if not pkt:
            continue
        if pkt.startswith((b"ACK ", b"NAK")):
            continue  # a server may acknowledge more than one common commit
        channel, payload = pkt[0], pkt[1:]
        if channel == 1:
            yield payload
        elif channel == 2:
            for line in payload.decode("utf-8", errors="replace").splitlines():
                if line.strip():
                    print(f"remote: {line.rstrip()}", file=sys.stderr)
        elif channel == 3:
            raise ProtocolError(f"Server error: {payload.decode('utf-8', errors='replace').strip()}")
        else:
            raise ProtocolError("Malformed side-band data")


class SmartTransportClient:
    """Clone, fetch, push and ls-remote against a Git server."""

    def __init__(self, url: str, token: Optional[str] = None):
        self.url = url
        self.token = token
        if parse_git_url(url)[0] == "file":
            raise TransportError(f"Not a network URL: {url}")

    def connect(self) -> None:
        """Connections are made per operation; here for symmetry."""

    disconnect = connect

    def ls_remote(self) -> RemoteRefs:
        with _Session(self.url, self.token, "git-upload-pack") as session:
            return session.refs

    ls_refs = ls_remote

    # ── Fetch ────────────────────────────────────────────────────────

    def clone(self, objects_dir: Path, depth: Optional[int] = None, filter_spec: Optional[str] = None,
              shallow_since: Optional[int] = None) -> Tuple[RemoteRefs, Optional[str]]:
        """Fetch all branches and tags; return them and the default branch."""
        with _Session(self.url, self.token, "git-upload-pack") as session:
            refs = session.refs
            self._fetch(session, objects_dir, refs.to_clone(), [], depth, filter_spec, shallow_since)
            return refs, refs.default_branch()

    def fetch(self, objects_dir: Path, want_shas: Optional[Iterable[str]] = None,
              have_shas: Optional[Iterable[str]] = None, depth: Optional[int] = None,
              filter_spec: Optional[str] = None, shallow_since: Optional[int] = None) -> int:
        """Fetch objects by ID, or everything that branches and tags point to.

        Returns the number of objects received. ``have_shas`` defaults to the
        recent history of the repository.
        """
        with _Session(self.url, self.token, "git-upload-pack") as session:
            if isinstance(want_shas, str):
                want_shas = [want_shas]
            wants = set(want_shas) if want_shas is not None else {
                sha for name, sha in session.refs.items() if name.startswith(("refs/heads/", "refs/tags/"))}
            haves = recent_commits(objects_dir.parent) if have_shas is None else list(have_shas)
            return self._fetch(session, objects_dir, wants, haves, depth, filter_spec, shallow_since)

    def _fetch(self, session: _Session, objects_dir: Path, wants: Set[str], haves: List[str],
               depth: Optional[int], filter_spec: Optional[str], shallow_since: Optional[int]) -> int:
        server = session.refs.capabilities
        deepen = depth is not None or shallow_since is not None
        if not deepen:
            wants = {sha for sha in wants if not odb.has_object(objects_dir, sha)}
        if not wants:
            return 0
        unlisted = wants - set(session.refs.values())
        if unlisted and not server & {"allow-reachable-sha1-in-want", "allow-any-sha1-in-want"}:
            raise ProtocolError(f"The server does not offer {min(unlisted)} for download")
        if (depth is not None and "shallow" not in server
                or shallow_since is not None and "deepen-since" not in server):
            raise ProtocolError("The server does not support shallow clones")
        if filter_spec and "filter" not in server:
            raise ProtocolError("The server does not support partial clones (--filter)")

        caps = [c for c in ("side-band-64k", "ofs-delta", "thin-pack", "no-progress", "include-tag") if c in server]
        if shallow_since is not None:
            caps.append("deepen-since")
        if filter_spec:
            caps.append("filter")
        body = io.BytesIO()
        for i, sha in enumerate(sorted(wants)):
            write_pkt_line(body, f"want {sha}{' ' + ' '.join(caps + [AGENT]) if i == 0 else ''}\n".encode())
        for sha in sorted(read_shallow(objects_dir.parent)):
            write_pkt_line(body, f"shallow {sha}\n".encode())
        if depth is not None:
            write_pkt_line(body, f"deepen {depth}\n".encode())
        if shallow_since is not None:
            write_pkt_line(body, f"deepen-since {shallow_since}\n".encode())
        if filter_spec:
            write_pkt_line(body, f"filter {filter_spec}\n".encode())
        write_flush(body)
        for sha in haves:
            write_pkt_line(body, f"have {sha}\n".encode())
        write_pkt_line(body, b"done\n")

        try:
            return self._receive(session.request(body.getvalue()), objects_dir, deepen, "side-band-64k" in caps)
        except EOFError:
            raise ProtocolError("The server closed the connection during the transfer") from None

    @staticmethod
    def _receive(stream: BinaryIO, objects_dir: Path, deepen: bool, sideband: bool) -> int:
        """Read the answer to a fetch request and store its objects."""
        changes: Dict[str, List[str]] = {"shallow": [], "unshallow": []}
        while deepen:
            line = read_pkt_line(stream)
            if line is None:
                break
            word, _, value = line.decode("utf-8", errors="replace").strip().partition(" ")
            if word not in changes:
                raise ProtocolError(value or word)
            changes[word].append(odb.check_sha(value))

        answer = (read_pkt_line(stream) or b"").decode("utf-8", errors="replace").strip()
        if not answer.startswith(("ACK ", "NAK")):
            raise ProtocolError(answer.partition("ERR ")[2] or f"Unexpected answer from server: {answer!r}")

        with tempfile.TemporaryFile() as spool:
            chunks = _read_sideband(stream) if sideband else iter(lambda: stream.read(1 << 16), b"")
            for chunk in chunks:
                spool.write(chunk)
            if not spool.tell():
                raise ProtocolError("The server sent no packfile")
            spool.flush()
            with mmap.mmap(spool.fileno(), 0, access=mmap.ACCESS_READ) as data:
                count = unpack_to_store(data, objects_dir)
        if deepen:
            update_shallow(objects_dir.parent, changes["shallow"], changes["unshallow"])
        return count

    # ── Push ─────────────────────────────────────────────────────────

    def push(self, objects_dir: Path, ref: str, old_sha: str, new_sha: str) -> str:
        """Set a reference of the remote; return ``"ok"``.

        ``old_sha`` is the value the remote must still have (40 zeros for a
        new reference); ``new_sha`` of 40 zeros deletes it.

        Raises:
            ProtocolError: the remote rejected the update.
        """
        with _Session(self.url, self.token, "git-receive-pack") as session:
            if session.refs.get(ref, odb.NULL_SHA) != old_sha:
                raise ProtocolError(f"{ref} changed on the remote in the meantime; fetch and try again")
            server = session.refs.capabilities
            caps = [c for c in ("report-status", "side-band-64k", "ofs-delta") if c in server]
            delete = new_sha == odb.NULL_SHA
            if delete:
                if "delete-refs" not in server:
                    raise ProtocolError("The server does not allow deleting references")
                caps.append("delete-refs")
            body = io.BytesIO()
            write_pkt_line(body, f"{old_sha} {new_sha} {ref}\0 {' '.join(caps + [AGENT])}".encode())
            write_flush(body)
            if not delete:
                shas = objects_to_send(objects_dir, [new_sha], session.refs.values())
                write_pack(body, len(shas), (odb.read_raw(objects_dir, sha) for sha in shas))
            stream = session.request(body.getvalue())
            if "report-status" in caps:
                if "side-band-64k" in caps:
                    stream = io.BytesIO(b"".join(_read_sideband(stream)))
                self._check_report(stream, ref)
            return "ok"

    @staticmethod
    def _check_report(stream: BinaryIO, ref: str) -> None:
        """Check the server's report: "unpack ok", then "ok <ref>"."""
        accepted = False
        with contextlib.suppress(EOFError):
            while True:
                line = read_pkt_line(stream)
                if line is None:
                    break
                text = line.decode("utf-8", errors="replace").strip()
                if text.startswith("unpack ") and text != "unpack ok":
                    raise ProtocolError(f"The remote could not store the objects: {text[7:]}")
                if text.startswith("ng "):
                    raise ProtocolError(f"Push rejected: {text[3:]}")
                accepted = accepted or text == f"ok {ref}"
        if not accepted:
            raise ProtocolError("The remote did not confirm the push")
