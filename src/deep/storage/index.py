"""
deep.storage.index
~~~~~~~~~~~~~~~~~~

The staging area: which blob each path will have in the next commit, plus
the file metadata that lets ``status`` skip files that have not changed.

On-disk layout (big-endian)::

    magic "DEEPIDX2" | version u8 | entry count u32 | SHA-256 of body
    per entry: path length u16 | path | object id (32 bytes) | mtime_ns u64
               | size u64 | path hash u64

A SHA-1 ID fills 20 of the 32 ID bytes. Version 3 uses the next four for the
entry's flags (executable, symlink, ...); an index without flags is still
written as version 2, which early releases can read.

A damaged index is never mistaken for an empty one, because committing an
empty index would delete every file. It is moved aside and rebuilt from HEAD.
"""

from __future__ import annotations

import hashlib
import logging
import os
import struct
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from deep.core.locks import IndexLock, _is_process_alive  # noqa: F401
from deep.utils.utils import AtomicWriter, DeepError

logger = logging.getLogger("deep.storage.index")

INDEX_MAGIC_V2 = b"DEEPIDX2"
INDEX_VERSION_V2 = 2
INDEX_VERSION_V3 = 3
INDEX_SIGNATURE_V1 = b"DPIX"

FLAG_SKIP_WORKTREE = 0x01  #: excluded by sparse checkout
FLAG_EXECUTABLE = 0x02
FLAG_SYMLINK = 0x04
FLAG_GITLINK = 0x08        #: submodule commit, carried along untouched
FLAG_CONFLICT = 0x10       #: unresolved merge conflict

_HEADER = struct.Struct(">8sBI32s")
_ENTRY = struct.Struct(">32sQQQ")
_U16 = struct.Struct(">H")

_MODE_FLAGS = {"100755": FLAG_EXECUTABLE, "120000": FLAG_SYMLINK, "160000": FLAG_GITLINK}


class CorruptIndexError(DeepError):
    """Raised when the index file is corrupted or invalid."""


def path_hash(path: str) -> int:
    """First 64 bits of SHA-256 over the path."""
    digest = hashlib.sha256(path.encode("utf-8", "surrogateescape")).digest()
    return struct.unpack(">Q", digest[:8])[0]


def mode_to_flags(mode: str) -> int:
    return _MODE_FLAGS.get(mode, 0)


@dataclass
class DeepIndexEntry:
    """Staged state of one path."""

    content_hash: str
    mtime_ns: int
    size: int
    path_hash: int
    flags: int = 0

    @property
    def skip_worktree(self) -> bool:
        return bool(self.flags & FLAG_SKIP_WORKTREE)

    @property
    def is_executable(self) -> bool:
        return bool(self.flags & FLAG_EXECUTABLE)

    @property
    def conflicted(self) -> bool:
        return bool(self.flags & FLAG_CONFLICT)

    @property
    def mode(self) -> str:
        """File mode as used in tree objects."""
        if self.flags & FLAG_GITLINK:
            return "160000"
        if self.flags & FLAG_SYMLINK:
            return "120000"
        return "100755" if self.flags & FLAG_EXECUTABLE else "100644"


def make_entry(path: str, sha: str, mode: str = "100644",
               st: Optional[os.stat_result] = None, extra_flags: int = 0) -> DeepIndexEntry:
    """Build an entry; without ``st`` the file is re-hashed on next status."""
    return DeepIndexEntry(
        content_hash=sha,
        mtime_ns=st.st_mtime_ns if st else 0,
        size=st.st_size if st else 0,
        path_hash=path_hash(path),
        flags=mode_to_flags(mode) | extra_flags,
    )


@dataclass
class DeepIndex:
    """In-memory index."""

    entries: Dict[str, DeepIndexEntry] = field(default_factory=dict)
    version: int = INDEX_VERSION_V2
    #: mtime of the index file this was read from (see :meth:`is_racy`).
    timestamp_ns: int = field(default=0, compare=False, repr=False)

    def is_racy(self, entry: DeepIndexEntry) -> bool:
        """True if equal stat data does not prove the file is unchanged.

        A file edited in the same clock tick in which the index was written
        keeps the recorded mtime, so such entries must be compared by content.
        """
        return entry.mtime_ns == 0 or (self.timestamp_ns > 0 and entry.mtime_ns >= self.timestamp_ns)

    def conflicts(self) -> List[str]:
        return sorted(p for p, e in self.entries.items() if e.conflicted)

    def to_binary(self) -> bytes:
        version = INDEX_VERSION_V3 if any(e.flags for e in self.entries.values()) else INDEX_VERSION_V2
        parts: List[bytes] = []
        for path in sorted(self.entries):
            entry = self.entries[path]
            raw_path = path.encode("utf-8", "surrogateescape")
            if len(raw_path) > 0xFFFF:
                raise DeepError(f"Path too long for the index: {path[:80]}...")
            object_id = bytes.fromhex(entry.content_hash)
            if entry.flags:
                if len(object_id) != 20:
                    raise DeepError(f"Invalid object ID for {path}: {entry.content_hash}")
                object_id += struct.pack(">I", entry.flags)
            p_hash = entry.path_hash if isinstance(entry.path_hash, int) else path_hash(path)
            parts.append(_U16.pack(len(raw_path)))
            parts.append(raw_path)
            parts.append(_ENTRY.pack(object_id, int(entry.mtime_ns or 0),
                                     int(entry.size or 0), p_hash))
        body = b"".join(parts)
        return _HEADER.pack(INDEX_MAGIC_V2, version, len(self.entries),
                            hashlib.sha256(body).digest()) + body

    @classmethod
    def from_binary(cls, data: bytes) -> "DeepIndex":
        """Deserialise with strict validation."""
        if not data:
            return cls()
        if data[:8] != INDEX_MAGIC_V2:
            try:
                if data[:4] == INDEX_SIGNATURE_V1:
                    return cls._from_v1(data)
                if data[:4] == b"DEEP":
                    return cls._from_legacy(data)
            except (struct.error, UnicodeDecodeError) as e:
                raise CorruptIndexError(f"Malformed legacy index: {e}") from e
            raise CorruptIndexError(f"Invalid DeepIndex magic: {data[:8]!r}")
        if len(data) < _HEADER.size:
            raise CorruptIndexError("Index file truncated (header too short)")

        _, version, count, checksum = _HEADER.unpack_from(data)
        if version not in (INDEX_VERSION_V2, INDEX_VERSION_V3):
            raise CorruptIndexError(f"Unsupported DeepIndex version: {version}")
        if hashlib.sha256(memoryview(data)[_HEADER.size:]).digest() != checksum:
            raise CorruptIndexError("Index checksum mismatch (data corruption detected)")

        entries: Dict[str, DeepIndexEntry] = {}
        offset = _HEADER.size
        try:
            for _ in range(count):
                (length,) = _U16.unpack_from(data, offset)
                offset += 2
                path = data[offset:offset + length].decode("utf-8", "surrogateescape")
                offset += length
                object_id, mtime_ns, size, p_hash = _ENTRY.unpack_from(data, offset)
                offset += _ENTRY.size
                flags = 0
                if version == INDEX_VERSION_V3 or object_id.endswith(b"\x00" * 12):
                    flags = struct.unpack_from(">I", object_id, 20)[0]
                    object_id = object_id[:20]
                entries[path] = DeepIndexEntry(object_id.hex(), mtime_ns, size, p_hash, flags)
        except struct.error as e:
            raise CorruptIndexError(f"Malformed entry: {e}") from e
        if offset != len(data):
            raise CorruptIndexError(f"Trailing data in index: {len(data) - offset} extra bytes")
        return cls(entries=entries, version=version)

    @classmethod
    def _from_v1(cls, data: bytes) -> "DeepIndex":
        """``DPIX``: path hash 20s, mtime Q, size Q, id 20s, flags I, length H, path."""
        _, count, _ = struct.unpack_from(">III", data, 4)
        entries: Dict[str, DeepIndexEntry] = {}
        offset = 16
        for _ in range(count):
            _, mtime_ns, size, sha, flags, length = struct.unpack_from(">20sQQ20sIH", data, offset)
            offset += 62
            path = data[offset:offset + length].decode("utf-8")
            offset += length
            entries[path] = DeepIndexEntry(sha.hex(), mtime_ns, size, path_hash(path), flags & 0x03)
        return cls(entries=entries)

    @classmethod
    def _from_legacy(cls, data: bytes) -> "DeepIndex":
        """``DEEP``: length H, id 20s, size Q, mtime d, flags B, path."""
        (count,) = struct.unpack_from(">I", data, 8)
        entries: Dict[str, DeepIndexEntry] = {}
        offset = 12
        for _ in range(count):
            length, sha, size, mtime, flags = struct.unpack_from(">H20sQdB", data, offset)
            offset += 39
            path = data[offset:offset + length].decode("utf-8")
            offset += length
            entries[path] = DeepIndexEntry(sha.hex(), int(mtime * 1e9), size, path_hash(path), flags & 0x03)
        return cls(entries=entries)


# ── File access ──────────────────────────────────────────────────────

def _get_journal_path(dg_dir: Path) -> Path:
    """Write-intent marker of early releases; removed when found."""
    return dg_dir / "index.journal"


def _read_file(path: Path) -> Tuple[Optional[bytes], int]:
    """Contents and mtime of the index, retrying Windows sharing violations."""
    deadline = time.monotonic() + 2.0
    missing = 0
    while True:
        try:
            with open(path, "rb") as f:
                return f.read(), os.fstat(f.fileno()).st_mtime_ns
        except FileNotFoundError:
            missing += 1
            if missing >= 3:
                return None, 0
        except PermissionError:
            if time.monotonic() > deadline:
                raise
        time.sleep(0.005)


def _rebuild_from_head(dg_dir: Path) -> DeepIndex:
    """An index equal to HEAD; every file is compared by content afterwards."""
    from deep.core.refs import resolve_head
    from deep.core.worktree import flatten_tree
    from deep.storage.objects import Commit, read_object

    head = resolve_head(dg_dir) if (dg_dir / "HEAD").exists() else None
    if not head:
        return DeepIndex()
    commit = read_object(dg_dir / "objects", head)
    if not isinstance(commit, Commit):
        return DeepIndex()
    files = flatten_tree(dg_dir / "objects", commit.tree_sha)
    return DeepIndex(entries={p: make_entry(p, sha, mode) for p, (mode, sha) in files.items()})


def read_index(dg_dir: Path) -> DeepIndex:
    """Read the index without taking a lock (writers replace it atomically).

    Raises nothing for a missing index. A corrupt one is moved to
    ``index.corrupt.<time>`` and rebuilt from HEAD: staged changes then show
    up as unstaged ones, and no file content is lost.
    """
    path = dg_dir / "index"
    journal = _get_journal_path(dg_dir)
    if journal.exists() or any(dg_dir.glob("index.backup_tx_*")):
        # Taking the lock triggers recovery if its last owner died.
        try:
            with IndexLock(dg_dir, timeout=0.05):
                if journal.exists():
                    journal.unlink()
        except (TimeoutError, OSError):
            pass

    data, mtime_ns = _read_file(path)
    if data is None:
        return DeepIndex()
    try:
        index = DeepIndex.from_binary(data)
    except CorruptIndexError as e:
        # Rebuild before moving: if HEAD is unreadable too, nothing changes.
        index = _rebuild_from_head(dg_dir)
        saved = path.with_name(f"index.corrupt.{int(time.time())}")
        logger.error("Index corruption detected: %s. Moved to %s and rebuilt from HEAD.", e, saved.name)
        try:
            os.replace(path, saved)
        except OSError:
            pass
        if index.entries:
            write_index(dg_dir, index)
        return index
    index.timestamp_ns = mtime_ns
    if data[:8] != INDEX_MAGIC_V2:
        write_index(dg_dir, index)
    return index


def write_index(dg_dir: Path, index: DeepIndex) -> None:
    """Write the index atomically under the index lock."""
    with IndexLock(dg_dir):
        write_index_no_lock(dg_dir, index)


def write_index_no_lock(dg_dir: Path, index: DeepIndex) -> None:
    """Write the index; the caller holds the index lock."""
    if index.timestamp_ns:
        # Rewriting moves the index timestamp forward, which would make racy
        # entries look settled. Clear their mtime so they stay suspect.
        for entry in index.entries.values():
            if entry.mtime_ns and index.is_racy(entry):
                entry.mtime_ns = 0
        index.timestamp_ns = 0
    with AtomicWriter(dg_dir / "index") as f:
        f.write(index.to_binary())


read_index_no_lock = read_index


def add_to_index(dg_dir: Path, rel_path: str, sha: str, size: int, mtime_ns: int, flags: int = 0) -> None:
    add_multiple_to_index(dg_dir, [(rel_path, sha, size, mtime_ns, flags)])


def add_multiple_to_index(dg_dir: Path, entries: List[tuple]) -> None:
    """Stage ``(path, sha, size, mtime_ns[, flags])`` tuples."""
    with IndexLock(dg_dir):
        index = read_index(dg_dir)
        for rel_path, sha, size, mtime_ns, *rest in entries:
            _drop_shadowed(index, rel_path)
            index.entries[rel_path] = DeepIndexEntry(
                sha, mtime_ns, size, path_hash(rel_path), rest[0] if rest else 0)
        write_index_no_lock(dg_dir, index)


def _drop_shadowed(index: DeepIndex, path: str) -> None:
    """A path cannot be both a file and a directory: the new one wins."""
    parts = path.split("/")
    for i in range(1, len(parts)):
        index.entries.pop("/".join(parts[:i]), None)
    if path not in index.entries:
        prefix = path + "/"
        for other in [p for p in index.entries if p.startswith(prefix)]:
            del index.entries[other]


def remove_from_index(dg_dir: Path, rel_path: str) -> None:
    remove_multiple_from_index(dg_dir, [rel_path])


def remove_multiple_from_index(dg_dir: Path, rel_paths: List[str]) -> None:
    with IndexLock(dg_dir):
        index = read_index(dg_dir)
        for p in rel_paths:
            index.entries.pop(p, None)
        write_index_no_lock(dg_dir, index)
