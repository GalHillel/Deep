"""
deep.storage.objects
~~~~~~~~~~~~~~~~~~~~

Deep's object model. Four kinds of objects describe a repository:

- **Blob**: the raw contents of one file.
- **Tree**: a directory, mapping names to blobs and other trees.
- **Commit**: a tree plus metadata and parent commits.
- **Tag**: an annotated, named reference to another object.

The serialised form of all four is identical to Git's, so an object has the
same SHA-1 ID in both systems. Parsing is byte-faithful: an object that was
read and not modified serialises back to exactly the bytes it came from, even
if it carries headers that Deep does not interpret.

Where the bytes live on disk is the business of :mod:`deep.storage.odb`.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Dict, Iterable, List, Optional, Tuple

from deep.core.errors import DeepError
from deep.storage import odb
from deep.storage.odb import ObjectNotFoundError  # noqa: F401  (public name)
from deep.utils.utils import (
    AtomicWriter, get_local_timezone_offset, hash_bytes, resolve_cache_dir,
)

MODE_TREE = "40000"
MODE_FILE = "100644"
MODE_EXEC = "100755"
MODE_SYMLINK = "120000"
MODE_GITLINK = "160000"

#: Longest chain of legacy loose deltas that is followed before giving up.
MAX_DELTA_CHAIN_DEPTH = 50


class CorruptObjectError(Exception):
    """Raised when an object cannot be parsed."""


# ── Compatibility helpers over the raw layer ─────────────────────────

def _object_path(objects_dir: Path, sha: str, level: int = 2) -> Path:
    """Filesystem path of a loose object (see :func:`odb.loose_path`)."""
    return odb.loose_path(objects_dir, sha, level)


def walk_loose_shas(objects_dir: Path):
    """Yield all loose object SHAs, regardless of fan-out depth."""
    yield from odb.iter_loose(objects_dir)


_serialize = odb.encode
_deserialize = odb.decode


# ── Base class ───────────────────────────────────────────────────────

@dataclass
class DeepObject:
    """Base class for all content-addressable objects."""

    OBJ_TYPE: str = field(init=False, repr=False)

    def _encode(self) -> bytes:
        raise NotImplementedError

    def _state(self) -> tuple:
        """Everything :meth:`_encode` depends on, as a comparable value."""
        raise NotImplementedError

    def _remember(self, content: bytes) -> None:
        """Keep the original bytes for as long as no field changes."""
        self.__dict__["_source"] = (content, self._state())

    def serialize_content(self) -> bytes:
        """Return the content bytes (without the header)."""
        source = self.__dict__.get("_source")
        if source is not None and source[1] == self._state():
            return source[0]
        return self._encode()

    def full_serialize(self) -> bytes:
        """Return the full ``<type> <size>\\0<content>`` byte string."""
        return odb.encode(self.OBJ_TYPE, self.serialize_content())

    @property
    def sha(self) -> str:
        """SHA-1 hex digest of the full serialised form."""
        return hash_bytes(self.full_serialize())

    def write(self, objects_dir: Path) -> str:
        """Write the object to the object store and return its ID."""
        return odb.write_serialized(objects_dir, self.full_serialize())


# ── Blob ─────────────────────────────────────────────────────────────

@dataclass
class Blob(DeepObject):
    """The raw contents of a single file."""

    OBJ_TYPE: str = field(init=False, default="blob", repr=False)
    data: bytes = b""

    def __repr__(self) -> str:
        if os.environ.get("DEEP_DEBUG") == "1":
            return f"Blob(data={self.data!r})"
        return f"Blob(data={self.data[:64]!r}..., len={len(self.data)})"

    def serialize_content(self) -> bytes:
        return self.data

    @classmethod
    def from_content(cls, content: bytes) -> "Blob":
        return cls(data=content)


# ── Tree ─────────────────────────────────────────────────────────────

@dataclass
class TreeEntry:
    """One entry in a :class:`Tree`.

    Attributes:
        mode: ``"100644"`` file, ``"100755"`` executable, ``"120000"``
            symlink, ``"40000"`` directory, ``"160000"`` submodule commit.
        name: Basename of the file or directory.
        sha: ID of the referenced object.
    """
    mode: str
    name: str
    sha: str

    def __post_init__(self):
        # Index format v2 stored IDs zero-padded to 32 bytes.
        if len(self.sha) == 64 and self.sha.endswith("0" * 24):
            self.sha = self.sha[:40]
        if len(self.sha) != 40:
            raise ValueError(f"Invalid SHA-1 length in TreeEntry: {len(self.sha)} chars (expected 40)")
        if self.mode == "040000":
            self.mode = MODE_TREE

    @property
    def is_tree(self) -> bool:
        return self.mode == MODE_TREE

    @property
    def is_gitlink(self) -> bool:
        return self.mode == MODE_GITLINK

    @property
    def name_bytes(self) -> bytes:
        return self.name.encode("utf-8", "surrogateescape")


def check_entry_name(name: str) -> None:
    """Reject names that can never be a single path component."""
    if not name or name in (".", "..") or "/" in name or "\x00" in name:
        raise ValueError(f"Invalid file name in tree: {name!r}")


@dataclass
class Tree(DeepObject):
    """A directory: names mapped to blobs (files) or other trees."""

    OBJ_TYPE: str = field(init=False, default="tree", repr=False)
    entries: List[TreeEntry] = field(default_factory=list)

    def _state(self) -> tuple:
        return tuple((e.mode, e.name, e.sha) for e in self.entries)

    def _encode(self) -> bytes:
        """Serialise entries in Git order: bytewise, directories as ``name/``."""
        parts: List[bytes] = []
        seen = set()
        for entry in sorted(self.entries,
                            key=lambda e: e.name_bytes + (b"/" if e.is_tree else b"")):
            check_entry_name(entry.name)
            if entry.name in seen:
                raise ValueError(f"Duplicate entry in tree: {entry.name!r}")
            seen.add(entry.name)
            parts.append(entry.mode.encode("ascii") + b" " + entry.name_bytes
                         + b"\x00" + bytes.fromhex(entry.sha))
        return b"".join(parts)

    @classmethod
    def from_content(cls, content: bytes) -> "Tree":
        entries: List[TreeEntry] = []
        idx, limit = 0, len(content)
        while idx < limit:
            try:
                null_idx = content.index(b"\x00", idx)
                mode, name = content[idx:null_idx].split(b" ", 1)
                end = null_idx + 21
                if end > limit:
                    raise CorruptObjectError(f"Unexpected end of tree data for entry {name!r}")
                entries.append(TreeEntry(
                    mode=mode.decode("ascii"),
                    name=name.decode("utf-8", "surrogateescape"),
                    sha=content[null_idx + 1:end].hex()))
                idx = end
            except ValueError as e:
                raise CorruptObjectError(f"Tree parsing failed at offset {idx}: {e}")
        tree = cls(entries=entries)
        tree._remember(content)
        return tree


# ── Commit and tag parsing ───────────────────────────────────────────

_IDENT_RE = re.compile(r"^(.*?) (-?\d+) ([+-]\d{4})$", re.S)


def _decode_text(data: bytes, encoding: str = "utf-8") -> str:
    for enc in ("utf-8", encoding):
        try:
            return data.decode(enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("latin-1")


def _parse_headers(content: bytes) -> Tuple[List[Tuple[str, str]], str]:
    """Split an object into ``([(key, value)], message)``.

    Continuation lines (leading space) belong to the header above them, so
    multi-line headers such as ``gpgsig`` and ``mergetag`` stay in one piece.
    """
    head, _, body = content.partition(b"\n\n")
    headers: List[Tuple[str, str]] = []
    for line in _decode_text(head).split("\n"):
        if line.startswith(" ") and headers:
            key, value = headers[-1]
            headers[-1] = (key, value + "\n" + line[1:])
        elif line:
            key, _, value = line.partition(" ")
            headers.append((key, value))
    return headers, _decode_text(body, dict(headers).get("encoding", "utf-8"))


def _parse_ident(value: str) -> Tuple[str, int, str]:
    """``Name <email> 1700000000 +0200`` → ``(ident, timestamp, timezone)``."""
    m = _IDENT_RE.match(value)
    if m is None:
        return value, 0, "+0000"
    return m.group(1), int(m.group(2)), m.group(3)


# ── Commit ───────────────────────────────────────────────────────────

_LEGACY_SIG_RE = re.compile(
    r"^-----BEGIN PGP SIGNATURE-----\n(SIG:[^\n]+)\n-----END PGP SIGNATURE-----$")


@dataclass
class Commit(DeepObject):
    """A tree plus metadata and parent commits.

    ``signature`` is Deep's own HMAC signature (``SIG:<key>:<hex>``), stored
    in an ``x-deep-sig`` header. A signature made by another tool (PGP, SSH)
    is available as ``gpgsig``; it covers the exact original bytes, so it is
    dropped if the commit is modified.
    """

    OBJ_TYPE: str = field(init=False, default="commit", repr=False)
    tree_sha: str = ""
    parent_shas: List[str] = field(default_factory=list)
    author: str = "Deep User <user@deep>"
    committer: str = "Deep User <user@deep>"
    message: str = ""
    timestamp: int = field(default_factory=lambda: int(time.time()))
    timezone: str = field(default_factory=get_local_timezone_offset)
    sequence_id: int = 0  #: written by versions before 0.10; only kept
    signature: Optional[str] = None
    committer_timestamp: Optional[int] = None
    committer_timezone: Optional[str] = None
    gpgsig: Optional[str] = field(default=None, repr=False)

    def _state(self) -> tuple:
        return (self.tree_sha, tuple(self.parent_shas), self.author, self.committer,
                self.message, self.timestamp, self.timezone, self.sequence_id,
                self.signature, self.committer_timestamp, self.committer_timezone)

    @property
    def commit_time(self) -> int:
        """When the commit was created (the author date may be older)."""
        return self.timestamp if self.committer_timestamp is None else self.committer_timestamp

    def _encode(self) -> bytes:
        committer_tz = self.timezone if self.committer_timezone is None else self.committer_timezone
        lines = [f"tree {self.tree_sha}"]
        lines += [f"parent {p}" for p in self.parent_shas]
        lines.append(f"author {self.author} {self.timestamp} {self.timezone}")
        lines.append(f"committer {self.committer} {self.commit_time} {committer_tz}")
        if self.sequence_id:
            lines.append(f"x-deep-sequence {self.sequence_id}")
        if self.signature:
            lines.append("x-deep-sig " + self.signature.replace("\n", "\n "))
        lines += ["", self.message]
        return "\n".join(lines).encode("utf-8", "surrogateescape")

    @classmethod
    def from_content(cls, content: bytes) -> "Commit":
        headers, message = _parse_headers(content)
        commit = cls(message=message, timestamp=0, timezone="+0000",
                     author="", committer="")
        for key, value in headers:
            if key == "tree":
                commit.tree_sha = value
            elif key == "parent":
                commit.parent_shas.append(value)
            elif key == "author":
                commit.author, commit.timestamp, commit.timezone = _parse_ident(value)
            elif key == "committer":
                (commit.committer, commit.committer_timestamp,
                 commit.committer_timezone) = _parse_ident(value)
            elif key in ("x-deep-sequence", "sequence"):
                commit.sequence_id = int(value) if value.strip().isdigit() else 0
            elif key == "x-deep-sig":
                commit.signature = value
            elif key == "gpgsig":
                legacy = _LEGACY_SIG_RE.match(value.strip())
                if legacy:
                    commit.signature = legacy.group(1)
                else:
                    commit.gpgsig = value
        if (commit.committer_timestamp, commit.committer_timezone) == (commit.timestamp, commit.timezone):
            commit.committer_timestamp = commit.committer_timezone = None
        commit._remember(content)
        return commit


# ── Tag ──────────────────────────────────────────────────────────────

@dataclass
class Tag(DeepObject):
    """An annotated tag object."""

    OBJ_TYPE: str = field(init=False, default="tag", repr=False)
    target_sha: str = ""
    target_type: str = "commit"
    tag_name: str = ""
    tagger: str = ""
    message: str = ""
    timestamp: int = field(default_factory=lambda: int(time.time()))
    timezone: str = field(default_factory=get_local_timezone_offset)

    def _state(self) -> tuple:
        return (self.target_sha, self.target_type, self.tag_name, self.tagger,
                self.message, self.timestamp, self.timezone)

    def _encode(self) -> bytes:
        return "\n".join([
            f"object {self.target_sha}",
            f"type {self.target_type}",
            f"tag {self.tag_name}",
            f"tagger {self.tagger} {self.timestamp} {self.timezone}",
            "",
            self.message,
        ]).encode("utf-8", "surrogateescape")

    @classmethod
    def from_content(cls, content: bytes) -> "Tag":
        headers, message = _parse_headers(content)
        tag = cls(message=message, timestamp=0, timezone="+0000")
        for key, value in headers:
            if key == "object":
                tag.target_sha = value
            elif key == "type":
                tag.target_type = value
            elif key == "tag":
                tag.tag_name = value
            elif key == "tagger":
                tag.tagger, tag.timestamp, tag.timezone = _parse_ident(value)
        tag._remember(content)
        return tag


# ── Legacy storage objects (read support for old repositories) ───────

@dataclass
class DeltaObject(DeepObject):
    """A loose delta, as written by early releases instead of a blob."""

    OBJ_TYPE: str = field(init=False, default="delta", repr=False)
    base_sha: str = ""
    delta_data: bytes = b""

    def serialize_content(self) -> bytes:
        return self.base_sha.encode("ascii") + b"\n" + self.delta_data

    @classmethod
    def from_content(cls, content: bytes) -> "DeltaObject":
        base, _, delta = content.partition(b"\n")
        return cls(base_sha=base.decode("ascii"), delta_data=delta)


@dataclass
class Chunk(DeepObject):
    """One piece of a :class:`ChunkedBlob`."""

    OBJ_TYPE: str = field(init=False, default="chunk", repr=False)
    data: bytes = b""

    def __repr__(self) -> str:
        return f"Chunk(data={self.data[:64]!r}..., len={len(self.data)})"

    def serialize_content(self) -> bytes:
        return self.data

    @classmethod
    def from_content(cls, content: bytes) -> "Chunk":
        return cls(data=content)


@dataclass
class ChunkedBlob(DeepObject):
    """A large file stored as a list of chunk IDs.

    Early versions wrote these. They can be read, but are not written any more:
    the ID names the list and not the content, so it differs from Git's.
    """

    OBJ_TYPE: str = field(init=False, default="chunked_blob", repr=False)
    chunk_shas: List[str] = field(default_factory=list)

    def serialize_content(self) -> bytes:
        return "\n".join(self.chunk_shas).encode("ascii")

    @classmethod
    def from_content(cls, content: bytes) -> "ChunkedBlob":
        return cls(chunk_shas=content.decode("ascii").split())


_CLASSES = {
    "blob": Blob, "tree": Tree, "commit": Commit, "tag": Tag,
    "delta": DeltaObject, "chunk": Chunk, "chunked_blob": ChunkedBlob,
}


# ── Writing ──────────────────────────────────────────────────────────

def write_object(objects_dir: Path, obj: DeepObject) -> str:
    """Write an object and return its ID."""
    return obj.write(objects_dir)


# ── Reading ──────────────────────────────────────────────────────────

def parse_object(obj_type: str, content: bytes) -> DeepObject:
    """Parse object content into its class."""
    cls = _CLASSES.get(obj_type)
    if cls is None:
        raise ValueError(f"Unknown object type: {obj_type!r}")
    try:
        return cls.from_content(content)
    except CorruptObjectError:
        raise
    except Exception as e:
        raise CorruptObjectError(f"Failed to parse {obj_type}: {e}") from e


def _resolve_legacy(objects_dir: Path, sha: str, obj: DeepObject, depth: int = 0) -> DeepObject:
    """Turn legacy delta and chunk-list objects into the blob they describe."""
    if isinstance(obj, DeltaObject):
        if depth >= MAX_DELTA_CHAIN_DEPTH:
            raise ValueError(
                f"Deep: delta-chain depth exceeded ({MAX_DELTA_CHAIN_DEPTH}). "
                f"Object {sha} may be part of a cyclic or pathologically deep delta chain.")
        from deep.storage.delta import apply_delta
        base = parse_object(*odb.read_raw(objects_dir, obj.base_sha))
        base = _resolve_legacy(objects_dir, obj.base_sha, base, depth + 1)
        target = apply_delta(base.serialize_content(), obj.delta_data)
        try:
            kind, content = odb.decode(target)
            if kind in ("blob", "tree", "commit", "tag"):
                return parse_object(kind, content)
        except ValueError:
            pass
        return Blob(data=target)
    if isinstance(obj, ChunkedBlob):
        parts = []
        for chunk_sha in obj.chunk_shas:
            chunk = parse_object(*odb.read_raw(objects_dir, chunk_sha))
            if not isinstance(chunk, (Chunk, Blob)):
                raise ValueError(f"Expected chunk object for {chunk_sha}, got {type(chunk).__name__}")
            parts.append(chunk.data)
        return Blob(data=b"".join(parts))
    return obj


def fetch_promised(objects_dir: Path, shas: Iterable[str]) -> None:
    """Partial clones: fetch objects that were left out, all in one request.

    Does nothing in complete repositories.
    """
    from deep.core.config import get_promisor_remote
    url = get_promisor_remote(objects_dir.parent)
    missing = sorted({sha for sha in shas if not odb.has_object(objects_dir, sha)}) if url else []
    if not missing:
        return
    from deep.network.client import get_remote_client
    client = get_remote_client(url)
    try:
        # No "have" lines: having a commit would imply having its files.
        client.fetch(objects_dir, missing, [])
    finally:
        client.disconnect()


class _ObjectCache:
    """LRU cache of parsed objects, bounded by count and by total size."""

    MAX_ITEMS = 10240
    MAX_BYTES = 64 * 1024 * 1024
    MAX_ITEM_BYTES = 1024 * 1024

    def __init__(self) -> None:
        self._items: "OrderedDict[Tuple[str, str], Tuple[DeepObject, int]]" = OrderedDict()
        self._bytes = 0
        self._lock = threading.Lock()
        self.hits = self.misses = 0

    def get(self, key: Tuple[str, str]) -> Optional[DeepObject]:
        with self._lock:
            item = self._items.get(key)
            if item is None:
                self.misses += 1
                return None
            self.hits += 1
            self._items.move_to_end(key)
            return item[0]

    def put(self, key: Tuple[str, str], obj: DeepObject, size: int) -> None:
        if size > self.MAX_ITEM_BYTES:
            return
        with self._lock:
            if key in self._items:
                return
            self._items[key] = (obj, size)
            self._bytes += size
            while len(self._items) > self.MAX_ITEMS or self._bytes > self.MAX_BYTES:
                _, (_, old) = self._items.popitem(last=False)
                self._bytes -= old

    def clear(self) -> None:
        with self._lock:
            self._items.clear()
            self._bytes = 0

    def info(self) -> SimpleNamespace:
        return SimpleNamespace(hits=self.hits, misses=self.misses,
                               maxsize=self.MAX_ITEMS, currsize=len(self._items))


_cache = _ObjectCache()


def read_object(objects_dir: Path, sha: str) -> DeepObject:
    """Read, verify and parse an object from any storage backend.

    Raises:
        FileNotFoundError: the object does not exist.
        ValueError: the ID is malformed or the stored bytes are corrupt.
        CorruptObjectError: the bytes are intact but not a valid object.
    """
    if not sha or not isinstance(sha, str) or len(sha) != 40:
        raise ValueError(f"Invalid object SHA: {sha!r}")
    key = (str(objects_dir), sha)
    cached = _cache.get(key)
    if cached is not None:
        return cached
    try:
        obj_type, content = odb.read_raw(objects_dir, sha)
    except ObjectNotFoundError:
        try:
            fetch_promised(objects_dir, [sha])
        except (DeepError, OSError) as e:
            raise odb.ObjectNotFoundError(f"Object {sha} is missing and could not be fetched: {e}") from e
        obj_type, content = odb.read_raw(objects_dir, sha)
    try:
        obj = parse_object(obj_type, content)
    except CorruptObjectError as e:
        raise CorruptObjectError(f"Object {sha} is corrupted: {e}. Run 'deep fsck'.") from e
    obj = _resolve_legacy(objects_dir, sha, obj)
    _cache.put(key, obj, len(content))
    return obj


read_object.cache_clear = _cache.clear  # type: ignore[attr-defined]
read_object.cache_info = _cache.info  # type: ignore[attr-defined]


# ── Object graph ─────────────────────────────────────────────────────

def generate_object_index(dg_dir: Path) -> Dict[str, str]:
    """Write ``cache/object_index.json``: where every object is stored.

    A diagnostic listing (``loose`` or ``pack:<id>@<offset>``); lookups use
    the pack indexes directly.
    """
    objects_dir = dg_dir / ".deep" / "objects"
    if not objects_dir.exists():
        objects_dir = dg_dir / "objects"
    from deep.storage.pack import get_pack_store
    store = get_pack_store(objects_dir)
    index: Dict[str, str] = {}
    for pack_id in store.pack_ids():
        table = store.table(pack_id)
        for sha in table.shas():
            index[sha] = f"pack:{pack_id}@{table.find(sha)}"
    for sha in odb.iter_loose(objects_dir):
        index[sha] = "loose"

    cache_dir = resolve_cache_dir(dg_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    with AtomicWriter(cache_dir / "object_index.json", mode="w") as aw:
        aw.write(json.dumps(index, indent=2))
    return index


def read_shallow(dg_dir: Path) -> set:
    """Commits whose parents are deliberately absent (shallow clone)."""
    try:
        return set((dg_dir / "shallow").read_text(encoding="ascii").split())
    except (FileNotFoundError, NotADirectoryError):
        return set()


@dataclass
class Reachable:
    """Result of :func:`walk_reachable`."""

    shas: List[str] = field(default_factory=list)
    #: Path at which each blob or tree was first met.
    paths: Dict[str, str] = field(default_factory=dict)
    #: Objects that are referenced but not stored: ``{sha: referenced from}``.
    missing: Dict[str, str] = field(default_factory=dict)


def walk_reachable(objects_dir: Path, roots: Iterable[str],
                   exclude: Optional[set] = None) -> Reachable:
    """Every object reachable from ``roots``, not entering ``exclude``.

    Submodule commits are not part of the repository and are skipped, as are
    the parents of shallow commits. Anything else that cannot be found is
    reported in ``missing``; callers decide whether that is fatal.
    """
    result = Reachable()
    shallow = read_shallow(objects_dir.parent)
    seen = set(exclude or ())
    stack: List[Tuple[str, str, str]] = [(r, "", "ref") for r in roots if r]
    stack.reverse()
    while stack:
        sha, path, source = stack.pop()
        if sha in seen or sha == odb.NULL_SHA:
            continue
        seen.add(sha)
        try:
            kind, content = odb.read_raw(objects_dir, sha)
        except FileNotFoundError:
            result.missing[sha] = source
            continue
        result.shas.append(sha)
        if path:
            result.paths[sha] = path
        if kind == "commit":
            commit = Commit.from_content(content)
            if sha not in shallow:
                stack.extend((p, "", sha) for p in reversed(commit.parent_shas))
            stack.append((commit.tree_sha, "", sha))
        elif kind == "tree":
            prefix = path + "/" if path else ""
            for e in reversed(Tree.from_content(content).entries):
                if not e.is_gitlink and e.sha not in seen:
                    stack.append((e.sha, prefix + e.name, sha))
        elif kind == "tag":
            stack.append((Tag.from_content(content).target_sha, "", sha))
        elif kind == "delta":
            stack.append((DeltaObject.from_content(content).base_sha, path, sha))
        elif kind == "chunked_blob":
            stack.extend((c, path, sha) for c in ChunkedBlob.from_content(content).chunk_shas)
    return result


def get_reachable_objects(objects_dir: Path, shas: List[str], max_depth: Optional[int] = None,
                          filter_spec: Optional[str] = None,
                          shallow_since: Optional[int] = None) -> List[str]:
    """Objects reachable from ``shas``, with history depth and blob filters.

    Used to serve fetches. Missing objects are left out; use
    :func:`walk_reachable` where completeness matters.
    """
    if max_depth is None and filter_spec is None and shallow_since is None:
        return walk_reachable(objects_dir, shas).shas

    shallow = read_shallow(objects_dir.parent)
    blob_none = filter_spec == "blob:none"
    seen = set()
    queue = deque((sha, 1) for sha in shas)
    reachable: List[str] = []
    while queue:
        sha, depth = queue.popleft()
        if not sha or sha == odb.NULL_SHA or sha in seen:
            continue
        seen.add(sha)
        try:
            kind, content = odb.read_raw(objects_dir, sha)
        except FileNotFoundError:
            continue
        if kind == "commit":
            commit = Commit.from_content(content)
            if shallow_since is not None and commit.commit_time < shallow_since:
                continue
            queue.append((commit.tree_sha, depth))
            if sha not in shallow and (max_depth is None or depth < max_depth):
                queue.extend((p, depth + 1) for p in commit.parent_shas)
        elif kind == "tree":
            queue.extend((e.sha, depth) for e in Tree.from_content(content).entries
                         if not e.is_gitlink and (e.is_tree or not blob_none))
        elif kind == "tag":
            queue.append((Tag.from_content(content).target_sha, depth))
        reachable.append(sha)
    return reachable
