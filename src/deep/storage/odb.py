"""
deep.storage.odb
~~~~~~~~~~~~~~~~

The raw object database: one place that knows *where* objects live.

Every other layer (object model, pack writer, garbage collector, network
code) goes through these functions, so an object is found the same way
whether it is loose, packed or archived in a vault, and its bytes are always
verified against its name before they are returned.

Lookup order: loose (``xx/yy/rest``), loose legacy (``xx/rest``), packs, vaults.
"""

from __future__ import annotations

import hashlib
import os
import re
import zlib
from pathlib import Path
from typing import Iterator, List, Optional, Set, Tuple

from deep.utils.utils import AtomicWriter

SHA_RE = re.compile(r"^[0-9a-f]{40}$")
NULL_SHA = "0" * 40

#: Object types written by Deep releases that stored deltas and chunks as
#: first-class loose objects. They are still readable, never written.
LEGACY_TYPES = ("delta", "chunk", "chunked_blob")
_KNOWN_PREFIXES = (b"blob ", b"tree ", b"commit ", b"tag ",
                   b"delta ", b"chunked_blob ", b"chunk ")


class ObjectNotFoundError(FileNotFoundError):
    """The object is not present in any storage backend."""


class ObjectCorruptError(ValueError):
    """The stored bytes do not hash to the object's name."""


def check_sha(sha: object) -> str:
    if not isinstance(sha, str) or not SHA_RE.match(sha):
        raise ValueError(f"Invalid SHA format: {sha!r}")
    return sha


def loose_path(objects_dir: Path, sha: str, level: int = 2) -> Path:
    """Filesystem path of a loose object (level 2 is the native layout)."""
    check_sha(sha)
    if level == 1:
        return objects_dir / sha[:2] / sha[2:]
    return objects_dir / sha[:2] / sha[2:4] / sha[4:]


def encode(obj_type: str, content: bytes) -> bytes:
    """Canonical ``<type> <size>\\0<content>`` bytes; these are what is hashed."""
    return b"%s %d\x00" % (obj_type.encode("ascii"), len(content)) + content


def decode(raw: bytes) -> Tuple[str, bytes]:
    """Split canonical bytes into ``(type, content)``."""
    null_idx = raw.index(b"\x00")
    obj_type, size_str = raw[:null_idx].decode("ascii").split(" ", 1)
    content = raw[null_idx + 1:]
    if len(content) != int(size_str):
        raise ValueError(
            f"Object size mismatch: header says {size_str}, got {len(content)}")
    return obj_type, content


def object_sha(obj_type: str, content: bytes) -> str:
    h = hashlib.sha1(b"%s %d\x00" % (obj_type.encode("ascii"), len(content)))
    h.update(content)
    return h.hexdigest()


def _inflate_loose(data: bytes, sha: str) -> bytes:
    try:
        return zlib.decompress(data)
    except zlib.error:
        # The very first on-disk format was uncompressed.
        if data.startswith(_KNOWN_PREFIXES):
            return data
        raise ObjectCorruptError(
            f"Object {sha} is corrupted or in an unknown format.") from None


def find_loose(objects_dir: Path, sha: str) -> Optional[Path]:
    for level in (2, 1):
        p = loose_path(objects_dir, sha, level)
        if p.is_file():
            return p
    return None


def read_loose(objects_dir: Path, sha: str) -> Optional[bytes]:
    for level in (2, 1):
        try:
            data = loose_path(objects_dir, sha, level).read_bytes()
        except (FileNotFoundError, NotADirectoryError):
            continue
        raw = _inflate_loose(data, sha)
        if hashlib.sha1(raw).hexdigest() != sha:
            raise ObjectCorruptError(f"Corrupt object {sha} (hash mismatch).")
        return raw
    return None


def _read_vault(objects_dir: Path, sha: str) -> Optional[bytes]:
    vault_dir = objects_dir / "vault"
    if not vault_dir.is_dir():
        return None
    from deep.storage.vault import open_vault
    for v_path in vault_dir.glob("*.dvpf"):
        hit = open_vault(v_path).get_object(sha)
        if hit:
            raw = encode(*hit)
            if hashlib.sha1(raw).hexdigest() != sha:
                raise ObjectCorruptError(f"Corrupt object {sha} in {v_path.name}.")
            return raw
    return None


def read_serialized(objects_dir: Path, sha: str) -> bytes:
    """Return the verified canonical bytes of an object from any backend.

    A corrupt loose copy does not hide an intact packed one.
    """
    check_sha(sha)
    loose_error: Optional[ObjectCorruptError] = None
    try:
        raw = read_loose(objects_dir, sha)
        if raw is not None:
            return raw
    except ObjectCorruptError as exc:
        loose_error = exc

    from deep.storage.pack import get_pack_store
    raw = get_pack_store(objects_dir).read_serialized(sha)
    if raw is None:
        raw = _read_vault(objects_dir, sha)
    if raw is not None:
        return raw
    if loose_error is not None:
        raise loose_error
    raise ObjectNotFoundError(
        f"Object {sha} not found in loose or pack storage.")


def read_raw(objects_dir: Path, sha: str) -> Tuple[str, bytes]:
    """Return ``(type, content)`` for an object from any backend."""
    return decode(read_serialized(objects_dir, sha))


def has_object(objects_dir: Path, sha: str) -> bool:
    """True if the object exists in any backend (contents are not verified)."""
    if not isinstance(sha, str) or not SHA_RE.match(sha):
        return False
    if find_loose(objects_dir, sha) is not None:
        return True
    from deep.storage.pack import get_pack_store
    if get_pack_store(objects_dir).find(sha) is not None:
        return True
    vault_dir = objects_dir / "vault"
    if vault_dir.is_dir():
        from deep.storage.vault import open_vault
        for v_path in vault_dir.glob("*.dvpf"):
            if open_vault(v_path).get_object(sha):
                return True
    return False


def write_serialized(objects_dir: Path, raw: bytes, sha: Optional[str] = None) -> str:
    """Store canonical bytes as a loose object (no-op when already loose)."""
    actual = hashlib.sha1(raw).hexdigest()
    if sha is not None and sha != actual:
        raise ObjectCorruptError(f"Refusing to store {sha}: content hashes to {actual}")
    existing = find_loose(objects_dir, actual)
    if existing is not None:
        try:
            os.utime(existing)  # it is in use again, so a running gc must not see it as old
        except OSError:
            pass
        return actual
    with AtomicWriter(loose_path(objects_dir, actual)) as aw:
        aw.write(zlib.compress(raw))
    return actual


def write_raw(objects_dir: Path, obj_type: str, content: bytes) -> str:
    """Store an object and return its ID."""
    return write_serialized(objects_dir, encode(obj_type, content))


def iter_loose(objects_dir: Path) -> Iterator[str]:
    """Yield the IDs of all loose objects, whatever their fan-out depth."""
    objects_dir = Path(objects_dir)
    if not objects_dir.is_dir():
        return
    for top in sorted(os.listdir(objects_dir)):
        base = objects_dir / top
        if len(top) != 2 or not base.is_dir():
            continue
        for name in sorted(os.listdir(base)):
            if len(name) == 38:
                sha = top + name
                if SHA_RE.match(sha):
                    yield sha
            elif len(name) == 2 and (base / name).is_dir():
                for rest in sorted(os.listdir(base / name)):
                    sha = top + name + rest
                    if SHA_RE.match(sha):
                        yield sha


def all_object_shas(objects_dir: Path) -> Set[str]:
    """IDs of every object in every backend."""
    from deep.storage.pack import get_pack_store
    shas = set(iter_loose(objects_dir))
    shas.update(get_pack_store(objects_dir).all_shas())
    vault_dir = objects_dir / "vault"
    if vault_dir.is_dir():
        from deep.storage.vault import open_vault
        for v_path in vault_dir.glob("*.dvpf"):
            shas.update(open_vault(v_path).list_shas())
    return shas


def find_by_prefix(objects_dir: Path, prefix: str) -> List[str]:
    """All object IDs starting with ``prefix`` (4-40 hex characters)."""
    prefix = prefix.lower()
    if not re.fullmatch(r"[0-9a-f]{4,40}", prefix):
        return []
    found: Set[str] = set()
    base = objects_dir / prefix[:2]
    if base.is_dir():
        for name in os.listdir(base):
            if len(name) == 38:
                if (prefix[:2] + name).startswith(prefix):
                    found.add(prefix[:2] + name)
            elif name == prefix[2:4] and (base / name).is_dir():
                for rest in os.listdir(base / name):
                    sha = prefix[:4] + rest
                    if sha.startswith(prefix) and SHA_RE.match(sha):
                        found.add(sha)
    from deep.storage.pack import get_pack_store
    found.update(get_pack_store(objects_dir).find_by_prefix(prefix))
    return sorted(found)
