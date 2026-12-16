"""
deep.storage.pack
~~~~~~~~~~~~~~~~~

Deep's storage packs: many objects in one file, delta-compressed.

``pack-<id>.pack``
    ``"PACK"``, version (u32), object count (u32), entries, SHA-1 trailer.
    An entry is ``<kind: u8> <compressed size: u64>``, for deltas followed by
    the 20-byte ID of the base, then the zlib stream. The payload is the
    object's canonical bytes (``<type> <size>\\0<content>``) or a delta
    between two canonical buffers.

``pack-<id>.idx``
    ``"DIDX"``, version (u32), 256-entry cumulative fan-out, sorted 20-byte
    IDs, then the 8-byte offset of each.

This is *not* Git's packfile format, which Deep only speaks on the wire (see
:mod:`deep.objects.packfile`).

Write protocol: a pack is written to a temporary file, synced, read back and
verified object by object, and only then renamed into place. The index is
renamed last, so a pack is visible only once it is complete.
"""

from __future__ import annotations

import hashlib
import io
import os
import struct
import tempfile
import threading
import zlib
from collections import OrderedDict
from pathlib import Path
from typing import BinaryIO, Callable, Dict, Iterable, List, Optional, Tuple, Union

from deep.storage import odb
from deep.storage.delta import DeltaIndex, apply_delta, create_delta
from deep.utils.utils import AtomicWriter

PACK_SIGNATURE = b"PACK"
PACK_VERSION = 1
IDX_SIGNATURE = b"DIDX"
IDX_VERSION = 1

_TYPE_IDS = {"blob": 1, "tree": 2, "commit": 3, "tag": 4, "chunk": 5, "chunked_blob": 6}
_DELTA = 7
_FANOUT = 8
_SHA_TABLE = _FANOUT + 256 * 4

DELTA_WINDOW = 10
MAX_CHAIN_DEPTH = 10
#: Transfers with more objects than this are stored as a pack.
LOOSE_LIMIT = 100
MAX_DELTA_INPUT = 4 * 1024 * 1024
#: Upper bound for a single unpacked object; stops decompression bombs.
MAX_OBJECT_SIZE = int(os.environ.get("DEEP_MAX_OBJECT_SIZE", str(1024 * 1024 * 1024)))


class PackError(ValueError):
    """A pack or pack index is malformed."""


# ── Index ────────────────────────────────────────────────────────────

class PackIndexTable:
    """A parsed ``.idx``: binary search over a sorted table of IDs."""

    __slots__ = ("count", "_fanout", "_shas", "_offsets")

    def __init__(self, data: bytes) -> None:
        if len(data) < _SHA_TABLE or data[:4] != IDX_SIGNATURE:
            raise PackError("Invalid pack index")
        self._fanout = struct.unpack_from(">256I", data, _FANOUT)
        self.count = self._fanout[255]
        offsets_at = _SHA_TABLE + self.count * 20
        if len(data) < offsets_at + self.count * 8:
            raise PackError("Truncated pack index")
        self._shas = data[_SHA_TABLE:offsets_at]
        self._offsets = data[offsets_at:offsets_at + self.count * 8]

    def sha_at(self, i: int) -> str:
        return self._shas[i * 20:i * 20 + 20].hex()

    def _lower_bound(self, key: bytes) -> int:
        first = key[0]
        lo = self._fanout[first - 1] if first else 0
        hi = self._fanout[first]
        while lo < hi:
            mid = (lo + hi) // 2
            if self._shas[mid * 20:mid * 20 + 20] < key:
                lo = mid + 1
            else:
                hi = mid
        return lo

    def find(self, sha: str) -> Optional[int]:
        key = bytes.fromhex(sha)
        i = self._lower_bound(key)
        if i < self.count and self._shas[i * 20:i * 20 + 20] == key:
            return struct.unpack_from(">Q", self._offsets, i * 8)[0]
        return None

    def find_by_prefix(self, prefix: str) -> List[str]:
        i = self._lower_bound(bytes.fromhex(prefix.ljust(40, "0")))
        found = []
        while i < self.count and self.sha_at(i).startswith(prefix):
            found.append(self.sha_at(i))
            i += 1
        return found

    def shas(self) -> List[str]:
        return [self.sha_at(i) for i in range(self.count)]


def build_index(offsets: Dict[str, int]) -> bytes:
    """Serialise a fan-out index for ``{sha: offset}``."""
    shas = sorted(offsets)
    fanout = [0] * 256
    for sha in shas:
        fanout[int(sha[:2], 16)] += 1
    for i in range(1, 256):
        fanout[i] += fanout[i - 1]
    return b"".join([
        IDX_SIGNATURE, struct.pack(">I", IDX_VERSION),
        struct.pack(">256I", *fanout),
        bytes.fromhex("".join(shas)),
        struct.pack(f">{len(shas)}Q", *(offsets[s] for s in shas)),
    ])


# ── Reading ──────────────────────────────────────────────────────────

def _inflate(data: bytes) -> bytes:
    d = zlib.decompressobj()
    out = d.decompress(data, MAX_OBJECT_SIZE + 1)
    if len(out) > MAX_OBJECT_SIZE:
        raise PackError(f"Pack entry exceeds maximum allowed size of {MAX_OBJECT_SIZE} bytes")
    if not d.eof:
        raise PackError("Corrupt pack entry: truncated zlib stream")
    return out


def _read_entry(f: BinaryIO, offset: int) -> Tuple[Optional[str], bytes]:
    """Return ``(base_sha or None, payload)`` for the entry at ``offset``."""
    f.seek(offset)
    header = f.read(9)
    if len(header) != 9:
        raise PackError("Truncated pack entry")
    kind, size = struct.unpack(">BQ", header)
    base = f.read(20).hex() if kind == _DELTA else None
    data = f.read(size)
    if len(data) != size:
        raise PackError("Truncated pack entry")
    try:
        return base, _inflate(data)
    except zlib.error as exc:
        raise PackError(f"Corrupt pack entry: {exc}") from None


class PackStore:
    """All packs of one object directory, with their indexes in memory.

    Pack data is opened per read rather than mapped: Windows cannot delete a
    mapped file, and ``gc`` has to be able to retire old packs.
    """

    _BASE_CACHE_BYTES = 16 * 1024 * 1024

    def __init__(self, objects_dir: Path) -> None:
        self.objects_dir = objects_dir
        self.pack_dir = objects_dir / "pack"
        self._lock = threading.RLock()
        self._tables: Dict[str, PackIndexTable] = {}
        self._stamp: Optional[tuple] = None
        self._bases: "OrderedDict[str, bytes]" = OrderedDict()
        self._bases_size = 0
        self._intact: Dict[str, bool] = {}

    def refresh(self) -> bool:
        """Re-scan the pack directory. Returns True if anything changed."""
        stamp = []
        try:
            with os.scandir(self.pack_dir) as it:
                for e in it:
                    if e.name.startswith("pack-") and e.name.endswith(".idx"):
                        st = e.stat()
                        stamp.append((e.name, st.st_size, st.st_mtime_ns))
        except (FileNotFoundError, NotADirectoryError):
            pass
        key = tuple(sorted(stamp))
        with self._lock:
            if key == self._stamp:
                return False
            tables: Dict[str, PackIndexTable] = {}
            for name, _, _ in key:
                pack_id = name[len("pack-"):-len(".idx")]
                if not self.pack_path(pack_id).exists():
                    continue
                try:
                    tables[pack_id] = PackIndexTable((self.pack_dir / name).read_bytes())
                except (PackError, OSError):
                    continue
            self._tables, self._stamp = tables, key
            self._bases.clear()
            self._bases_size = 0
            return True

    def pack_ids(self) -> List[str]:
        self.refresh()
        return sorted(self._tables)

    def table(self, pack_id: str) -> PackIndexTable:
        return self._tables[pack_id]

    def pack_path(self, pack_id: str) -> Path:
        return self.pack_dir / f"pack-{pack_id}.pack"

    def _lookup(self, sha: str) -> Optional[Tuple[str, int]]:
        for pack_id, table in list(self._tables.items()):
            offset = table.find(sha)
            if offset is not None:
                return pack_id, offset
        return None

    def find(self, sha: str) -> Optional[Tuple[str, int]]:
        """``(pack id, offset)`` of an object, or None."""
        hit = self._lookup(sha)
        if hit is None and self.refresh():
            hit = self._lookup(sha)
        return hit

    def all_shas(self) -> List[str]:
        self.refresh()
        seen: Dict[str, None] = {}
        for table in list(self._tables.values()):
            seen.update(dict.fromkeys(table.shas()))
        return list(seen)

    def find_by_prefix(self, prefix: str) -> List[str]:
        self.refresh()
        found: List[str] = []
        for table in list(self._tables.values()):
            found.extend(table.find_by_prefix(prefix))
        return found

    def _remember_base(self, sha: str, raw: bytes) -> None:
        if len(raw) > self._BASE_CACHE_BYTES // 4:
            return
        with self._lock:
            if sha in self._bases:
                return
            self._bases[sha] = raw
            self._bases_size += len(raw)
            while self._bases_size > self._BASE_CACHE_BYTES:
                _, old = self._bases.popitem(last=False)
                self._bases_size -= len(old)

    def read_serialized(self, sha: str) -> Optional[bytes]:
        """Verified canonical bytes of a packed object, or None if not packed."""
        while True:
            hit = self.find(sha)
            if hit is None:
                return None
            try:
                return self._materialize(sha, *hit)
            except FileNotFoundError:
                # A concurrent gc replaced the pack between lookup and open.
                if not self.refresh():
                    raise

    def _has_old_id(self, raw: bytes, pack_id: str) -> bool:
        """Whether a blob is listed under another ID on purpose, not by damage.

        Versions before 0.9 gave large files the ID of their list of chunks,
        and kept it when they packed the content. The checksum of the whole
        pack tells such a file from a damaged one.
        """
        if not raw.startswith(b"blob "):
            return False
        if pack_id not in self._intact:
            digest = hashlib.sha1()
            with open(self.pack_path(pack_id), "rb") as f:
                left = os.fstat(f.fileno()).st_size - 20
                while left > 0:
                    chunk = f.read(min(left, 1 << 20))
                    digest.update(chunk)
                    left -= len(chunk) or left
                self._intact[pack_id] = f.read(20) == digest.digest()
        return self._intact[pack_id]

    def _materialize(self, sha: str, pack_id: str, offset: int) -> bytes:
        table = self._tables.get(pack_id)
        deltas: List[bytes] = []
        visited = {sha}
        with open(self.pack_path(pack_id), "rb") as f:
            while True:
                base, payload = _read_entry(f, offset)
                if base is None:
                    raw = payload
                    break
                deltas.append(payload)
                if base in visited:
                    raise PackError(f"Cyclic delta chain at {base}")
                visited.add(base)
                cached = self._bases.get(base)
                if cached is not None:
                    raw = cached
                    break
                base_offset = table.find(base) if table is not None else None
                if base_offset is None:
                    raw = odb.read_serialized(self.objects_dir, base)
                    break
                offset = base_offset
        for payload in reversed(deltas):
            raw = apply_delta(raw, payload)
        if hashlib.sha1(raw).hexdigest() != sha and not self._has_old_id(raw, pack_id):
            raise odb.ObjectCorruptError(
                f"Corrupt object {sha} in pack-{pack_id} (hash mismatch).")
        self._remember_base(sha, raw)
        return raw


_stores: Dict[str, PackStore] = {}
_stores_lock = threading.Lock()


def get_pack_store(objects_dir: Path) -> PackStore:
    """Shared :class:`PackStore` for an object directory."""
    key = os.path.abspath(str(objects_dir))
    with _stores_lock:
        store = _stores.get(key)
        if store is None:
            store = _stores[key] = PackStore(Path(objects_dir))
        return store


class PackReader:
    """Object-level view of a repository's packs."""

    def __init__(self, dg_dir: Path):
        self.dg_dir = dg_dir
        self.pack_dir = dg_dir / "objects" / "pack"
        self._store = get_pack_store(dg_dir / "objects")

    def get_object(self, sha: str):
        """Return the parsed object, or None if it is not in any pack."""
        raw = self._store.read_serialized(sha)
        if raw is None:
            return None
        from deep.storage.objects import parse_object
        return parse_object(*odb.decode(raw))

    def get_all_shas(self) -> List[str]:
        return self._store.all_shas()


# ── Writing ──────────────────────────────────────────────────────────

def _plan(objects_dir: Path, shas: Iterable[str],
          hints: Dict[str, str]) -> List[Tuple[str, str, int, str]]:
    """Entry order: by type, then path, then largest first."""
    order = []
    for sha in dict.fromkeys(shas):
        obj_type, content = odb.read_raw(objects_dir, sha)
        order.append((obj_type, hints.get(sha, ""), -len(content), sha))
    order.sort()
    return order


def _best_delta(raw: bytes, window: List[list]) -> Tuple[Optional[str], bytes, int]:
    """Smallest acceptable delta against the window: ``(base, delta, depth)``."""
    best: Tuple[Optional[str], bytes, int] = (None, b"", 0)
    if not 64 <= len(raw) <= MAX_DELTA_INPUT:
        return best
    budget = len(raw) // 2
    for entry in reversed(window):
        base_sha, base_raw, depth, index = entry
        if depth >= MAX_CHAIN_DEPTH or not len(raw) // 2 <= len(base_raw) <= len(raw) * 4:
            continue
        if index is None:
            index = entry[3] = DeltaIndex(base_raw)
        delta = create_delta(base_raw, raw, index, max_size=budget)
        if delta:
            best = (base_sha, delta, depth + 1)
            budget = len(delta) - 1
            if len(delta) < 64:
                break
    return best


def _write_entries(f: BinaryIO, objects_dir: Path, order) -> Tuple[Dict[str, int], str]:
    """Write a complete pack stream; return ``(offsets, pack id)``."""
    digest = hashlib.sha1()
    position = 0

    def emit(data: bytes) -> None:
        nonlocal position
        f.write(data)
        digest.update(data)
        position += len(data)

    emit(PACK_SIGNATURE + struct.pack(">II", PACK_VERSION, len(order)))
    offsets: Dict[str, int] = {}
    window: List[list] = []  # [sha, raw, chain depth, lazily built DeltaIndex]
    window_type = None

    for obj_type, _, _, sha in order:
        if obj_type != window_type:
            window, window_type = [], obj_type
        raw = odb.read_serialized(objects_dir, sha)
        offsets[sha] = position
        base_sha, delta, depth = _best_delta(raw, window)
        if base_sha is not None:
            body = zlib.compress(delta)
            emit(struct.pack(">BQ", _DELTA, len(body)) + bytes.fromhex(base_sha))
        else:
            body = zlib.compress(raw)
            emit(struct.pack(">BQ", _TYPE_IDS.get(obj_type, 0), len(body)))
        emit(body)
        if len(raw) <= MAX_DELTA_INPUT:
            window.append([sha, raw, depth, None])
            if len(window) > DELTA_WINDOW:
                window.pop(0)

    trailer = digest.digest()
    f.write(trailer)
    digest.update(trailer)
    return offsets, digest.hexdigest()


def _write_plain(f: BinaryIO, count: int, raws: Iterable[bytes]) -> Tuple[Dict[str, int], str]:
    """Write objects without deltas, one at a time."""
    digest = hashlib.sha1()
    position = 0
    offsets: Dict[str, int] = {}

    def emit(data: bytes) -> None:
        nonlocal position
        f.write(data)
        digest.update(data)
        position += len(data)

    emit(PACK_SIGNATURE + struct.pack(">II", PACK_VERSION, count))
    for raw in raws:
        offsets[hashlib.sha1(raw).hexdigest()] = position
        body = zlib.compress(raw)
        emit(struct.pack(">BQ", _TYPE_IDS.get(odb.decode(raw)[0], 0), len(body)))
        emit(body)
        count -= 1
    if count:
        raise PackError("Wrong number of objects for pack")
    trailer = digest.digest()
    emit(trailer)
    return offsets, digest.hexdigest()


def _verify_entries(f: BinaryIO, offsets: Dict[str, int], objects_dir: Path) -> None:
    """Read every object back from a new pack and check its hash."""
    cache: "OrderedDict[str, bytes]" = OrderedDict()

    def load(sha: str, depth: int = 0) -> bytes:
        if sha in cache:
            return cache[sha]
        if depth > MAX_CHAIN_DEPTH:
            raise PackError("Delta chain too deep")
        base, payload = _read_entry(f, offsets[sha])
        raw = payload if base is None else apply_delta(load(base, depth + 1), payload)
        if hashlib.sha1(raw).hexdigest() != sha and raw != odb.read_serialized(objects_dir, sha):
            raise PackError(f"Verification of new pack failed for {sha}")
        cache[sha] = raw
        while len(cache) > 4 * DELTA_WINDOW:
            cache.popitem(last=False)
        return raw

    for sha in offsets:
        load(sha)


class PackWriter:
    """Create a new pack from a list of object IDs."""

    def __init__(self, dg_dir: Path):
        self.dg_dir = dg_dir
        self.objects_dir = dg_dir / "objects"
        self.pack_dir = self.objects_dir / "pack"
        self.pack_dir.mkdir(parents=True, exist_ok=True)

    def create_pack(self, shas: Iterable[str],
                    path_hints: Optional[Dict[str, str]] = None) -> Tuple[str, str]:
        """Pack the given objects and return ``(pack id, index checksum)``.

        ``path_hints`` maps blob/tree IDs to the path they were found at.
        Versions of one file then become neighbours in the delta window,
        which is where nearly all of the compression comes from.

        Raises if any object is missing or fails verification; nothing is
        left behind in that case.
        """
        order = _plan(self.objects_dir, shas, path_hints or {})
        return self._publish(lambda f: _write_entries(f, self.objects_dir, order))

    def add_objects(self, count: int, raws: Iterable[bytes]) -> str:
        """Store received objects, given as canonical bytes, in a new pack.

        They are not delta-compressed against each other; ``deep repack``
        does that. Returns the pack ID.
        """
        return self._publish(lambda f: _write_plain(f, count, raws))[0]

    def _publish(self, write: Callable[[BinaryIO], Tuple[Dict[str, int], str]]) -> Tuple[str, str]:
        fd, tmp_name = tempfile.mkstemp(dir=str(self.pack_dir),
                                        prefix=f".tmp_deep_{os.getpid()}_")
        tmp = Path(tmp_name)
        try:
            with os.fdopen(fd, "w+b") as f:
                offsets, pack_id = write(f)
                f.flush()
                os.fsync(f.fileno())
                _verify_entries(f, offsets, self.objects_dir)
            pack_path = self.pack_dir / f"pack-{pack_id}.pack"
            if pack_path.exists():
                tmp.unlink()
            else:
                os.replace(tmp, pack_path)
        except BaseException:
            if tmp.exists():
                tmp.unlink()
            raise

        idx = build_index(offsets)
        with AtomicWriter(self.pack_dir / f"pack-{pack_id}.idx") as aw:
            aw.write(idx)
        get_pack_store(self.objects_dir).refresh()
        return pack_id, hashlib.sha1(idx).hexdigest()


def store_objects(objects_dir: Path, count: int, raws: Iterable[bytes]) -> int:
    """Store received objects: a few as loose files, many as one pack."""
    if count > LOOSE_LIMIT:
        PackWriter(objects_dir.parent).add_objects(count, raws)
    else:
        for raw in list(raws):  # complete and valid before anything is written
            odb.write_serialized(objects_dir, raw)
    return count


def create_pack(objects_dir: Path, shas: List[str]) -> bytes:
    """Build a pack in memory and return its bytes, for the Deep protocol.

    Nothing is added to the repository's own pack directory.
    """
    buf = io.BytesIO()
    _write_entries(buf, objects_dir, _plan(objects_dir, shas, {}))
    return buf.getvalue()


def unpack(stream_or_data: Union[bytes, BinaryIO], objects_dir: Path) -> int:
    """Store the objects of a received pack and return their number.

    The whole stream is parsed and its trailer verified before anything is
    written, so a truncated or tampered pack leaves no objects behind.
    """
    if isinstance(stream_or_data, (bytes, bytearray)):
        stream: BinaryIO = io.BytesIO(stream_or_data)
    else:
        stream = stream_or_data
    digest = hashlib.sha1()

    def read(n: int, hashed: bool = True) -> bytes:
        data = stream.read(n)
        while len(data) < n:
            more = stream.read(n - len(data))
            if not more:
                raise PackError("Unexpected end of pack stream")
            data += more
        if hashed:
            digest.update(data)
        return data

    if read(4) != PACK_SIGNATURE:
        raise PackError("Invalid packfile signature")
    version, count = struct.unpack(">II", read(8))
    if version != PACK_VERSION:
        raise PackError(f"Unsupported pack version {version}")

    objects: Dict[str, bytes] = {}
    for _ in range(count):
        kind, size = struct.unpack(">BQ", read(9))
        base = read(20).hex() if kind == _DELTA else None
        if size > MAX_OBJECT_SIZE:
            raise PackError(
                f"Pack entry exceeds maximum allowed size of {MAX_OBJECT_SIZE} bytes")
        try:
            raw = _inflate(read(size))
        except zlib.error:
            raise PackError("Corrupt pack entry: zlib decompression failed") from None
        if base is not None:
            source = objects.get(base)
            if source is None:
                source = odb.read_serialized(objects_dir, base)
            raw = apply_delta(source, raw)
        odb.decode(raw)
        objects[hashlib.sha1(raw).hexdigest()] = raw

    if digest.digest() != read(20, hashed=False):
        raise PackError("trailer SHA-1 mismatch")

    return store_objects(objects_dir, count, objects.values())
