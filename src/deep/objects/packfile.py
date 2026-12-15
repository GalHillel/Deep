"""
deep.objects.packfile
~~~~~~~~~~~~~~~~~~~~~

Git's version 2 packfile, the format objects travel in.

``"PACK"``, version, object count, entries, SHA-1 of everything before it.
An entry is a variable-length type and size followed by a zlib stream.
Deltas name their base by offset within the pack (OFS_DELTA) or by object ID
(REF_DELTA); in a "thin" pack that base may be an object the receiver has.

Deep stores objects in its own format, see :mod:`deep.storage.pack`.
"""

from __future__ import annotations

import hashlib
import io
import struct
import zlib
from typing import BinaryIO, Callable, Dict, Iterable, Iterator, List, NamedTuple, Optional, Sequence, Tuple

from deep.objects.delta import apply_delta
from deep.storage import odb
from deep.storage.pack import MAX_OBJECT_SIZE

PACK_SIGNATURE = b"PACK"
PACK_VERSION = 2
OBJ_OFS_DELTA = 6
OBJ_REF_DELTA = 7
TYPE_MAP = {1: "commit", 2: "tree", 3: "blob", 4: "tag"}
REVERSE_TYPE_MAP = {name: number for number, name in TYPE_MAP.items()}

#: Looks up the base of a thin delta: ``sha -> (type, content)``.
Resolver = Callable[[str], Tuple[str, bytes]]


class PackfileError(ValueError):
    """The packfile is malformed, truncated or incomplete."""


class _Entry(NamedTuple):
    index: int      # position in the pack
    offset: int     # where the entry starts
    kind: int
    size: int       # inflated size
    data: int       # where the zlib stream starts
    base: object    # offset or object ID of the delta base


class Packfile:
    """A packfile in memory or in an ``mmap``.

    Opening it verifies the trailer and finds every entry. ``objects()`` then
    resolves deltas depth first, so only one delta chain is held at a time.
    """

    def __init__(self, buffer) -> None:
        self._view = memoryview(buffer)
        size = len(self._view)
        if size < 32 or bytes(self._view[:4]) != PACK_SIGNATURE:
            raise PackfileError("Not a packfile (bad signature)")
        version, self.count = struct.unpack(">II", self._view[4:12])
        if version != PACK_VERSION:
            raise PackfileError(f"Unsupported packfile version: {version}")
        self._end = size - 20
        if hashlib.sha1(self._view[:self._end]).digest() != bytes(self._view[self._end:]):
            raise PackfileError("Packfile checksum mismatch: the transfer is incomplete or corrupt")
        self._entries = self._scan()

    def close(self) -> None:
        self._view.release()

    def _scan(self) -> List[_Entry]:
        entries = []
        pos = 12
        for index in range(self.count):
            offset = pos
            byte, pos = self._byte(pos)
            kind, size, shift = byte >> 4 & 7, byte & 15, 4
            while byte & 0x80:
                byte, pos = self._byte(pos)
                size |= (byte & 0x7F) << shift
                shift += 7
            base: object = None
            if kind == OBJ_OFS_DELTA:
                byte, pos = self._byte(pos)
                distance = byte & 0x7F
                while byte & 0x80:
                    byte, pos = self._byte(pos)
                    distance = (distance + 1) << 7 | byte & 0x7F
                base = offset - distance
            elif kind == OBJ_REF_DELTA:
                base = bytes(self._view[pos:pos + 20]).hex()
                pos += 20
            elif kind not in TYPE_MAP:
                raise PackfileError(f"Unknown object type {kind} in packfile")
            entries.append(_Entry(index, offset, kind, size, pos, base))
            _, pos = self._inflate(pos, size)
        if pos != self._end:
            raise PackfileError("Unexpected data after the last packfile entry")
        return entries

    def _byte(self, pos: int) -> Tuple[int, int]:
        if pos >= self._end:
            raise PackfileError("Unexpected end of packfile")
        return self._view[pos], pos + 1

    def _inflate(self, pos: int, size: int) -> Tuple[bytes, int]:
        """Inflate the stream at ``pos``; return it and the offset after it."""
        if size > MAX_OBJECT_SIZE:
            raise PackfileError(f"Object of {size} bytes exceeds the limit of {MAX_OBJECT_SIZE}")
        stream = zlib.decompressobj()
        out = []
        left = size + 1  # one byte more than declared reveals a wrong size
        step = size + (size >> 8) + 64
        try:
            while not stream.eof:
                chunk = self._view[pos:min(pos + step, self._end)]
                if not chunk:
                    raise PackfileError("Unexpected end of packfile")
                pos += len(chunk)
                piece = stream.decompress(chunk, left)
                left -= len(piece)
                out.append(piece)
                if left <= 0:
                    raise PackfileError("Object is larger than the packfile declares")
                if stream.unconsumed_tail:
                    pos -= len(stream.unconsumed_tail)
        except zlib.error as exc:
            raise PackfileError(f"Corrupt packfile entry: {exc}") from None
        if left != 1:
            raise PackfileError("Object is smaller than the packfile declares")
        return b"".join(out), pos - len(stream.unused_data)

    def objects(self, resolve: Optional[Resolver] = None) -> Iterator[Tuple[int, str, str, bytes]]:
        """Yield ``(index, sha, type, content)`` for every object.

        Raises:
            PackfileError: a delta base is neither here nor known to ``resolve``.
        """
        children: Dict[object, List[_Entry]] = {}
        for e in self._entries:
            if e.base is not None:
                children.setdefault(e.base, []).append(e)

        def expand(entry: Optional[_Entry], kind: str, content: bytes, sha: str):
            """Yield an object and everything that is a delta of it."""
            stack: List[Tuple[Optional[_Entry], str, bytes, str]] = [(entry, kind, content, sha)]
            pending: List[Tuple[_Entry, str, bytes]] = []
            while stack or pending:
                if not stack:
                    e, kind, base = pending.pop()
                    try:
                        content = apply_delta(base, self._inflate(e.data, e.size)[0])
                    except (ValueError, IndexError) as exc:
                        raise PackfileError(f"Corrupt delta in packfile: {exc}") from None
                    stack.append((e, kind, content, odb.object_sha(kind, content)))
                entry, kind, content, sha = stack.pop()
                if entry is not None:
                    yield entry.index, sha, kind, content
                    pending.extend((c, kind, content) for c in children.pop(entry.offset, ()))
                pending.extend((c, kind, content) for c in children.pop(sha, ()))

        for e in self._entries:
            if e.base is None:
                kind = TYPE_MAP[e.kind]
                content, _ = self._inflate(e.data, e.size)
                yield from expand(e, kind, content, odb.object_sha(kind, content))

        while children:
            progress = False
            for base in [b for b in children if isinstance(b, str)]:
                if base not in children or resolve is None:
                    continue
                try:
                    kind, content = resolve(base)
                except FileNotFoundError:
                    continue
                progress = True
                yield from expand(None, kind, content, base)
            if not progress:
                raise PackfileError(f"Packfile refers to {len(children)} unknown delta base(s)")


def parse_packfile(data: bytes, resolve: Optional[Resolver] = None) -> List[Tuple[str, bytes]]:
    """All objects of a packfile as ``(type, content)``, in pack order."""
    objects = sorted(Packfile(data).objects(resolve))
    return [(kind, content) for _, _, kind, content in objects]


def unpack_to_store(pack_data, objects_dir) -> int:
    """Verify a packfile and store all of its objects; return their number."""
    from deep.storage.pack import store_objects
    pack = Packfile(pack_data)
    try:
        return store_objects(
            objects_dir, pack.count,
            (odb.encode(kind, content) for _, _, kind, content in
             pack.objects(lambda sha: odb.read_raw(objects_dir, sha))))
    finally:
        pack.close()


# ── Writing ──────────────────────────────────────────────────────────

def _entry_header(kind: int, size: int) -> bytes:
    out = bytearray()
    byte = kind << 4 | size & 15
    size >>= 4
    while size:
        out.append(byte | 0x80)
        byte = size & 0x7F
        size >>= 7
    out.append(byte)
    return bytes(out)


def write_pack(f: BinaryIO, count: int, objects: Iterable[Tuple[str, bytes]]) -> None:
    """Write ``count`` objects, given as ``(type, content)``, as a packfile."""
    digest = hashlib.sha1()

    def emit(data: bytes) -> None:
        f.write(data)
        digest.update(data)

    emit(PACK_SIGNATURE + struct.pack(">II", PACK_VERSION, count))
    for kind, content in objects:
        if kind not in REVERSE_TYPE_MAP:
            raise PackfileError(f"Git has no object type '{kind}'")
        emit(_entry_header(REVERSE_TYPE_MAP[kind], len(content)))
        emit(zlib.compress(content))
        count -= 1
    if count:
        raise PackfileError("Wrong number of objects for packfile")
    f.write(digest.digest())


def build_pack(objects: Sequence[Tuple[str, bytes]]) -> bytes:
    """A packfile in memory."""
    buf = io.BytesIO()
    write_pack(buf, len(objects), objects)
    return buf.getvalue()
