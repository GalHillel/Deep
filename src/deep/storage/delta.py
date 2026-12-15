"""
deep.storage.delta
~~~~~~~~~~~~~~~~~~

Delta compression for Deep's storage packs.

A delta is ``<target size: u64>`` followed by instructions:

- ``0x80 <offset: u64> <length: u64>``: copy a range of the source
- ``0x00 <length: u64> <bytes>``: insert literal bytes

Matching works like rsync: the source is indexed at fixed block boundaries,
and the target is scanned at every byte offset for a block that exists in the
source. A hit is then extended in both directions, so one long unchanged
region costs a single copy instruction.
"""

from __future__ import annotations

import struct
from typing import Dict, List, Optional

BLOCK_SIZE = 16
#: Blocks that repeat more often than this (zero padding, separators) keep
#: only their first positions; unbounded buckets make matching quadratic.
MAX_CANDIDATES = 8
MAX_TARGET_SIZE = 2 * 1024 * 1024 * 1024

_COPY = 0x80
_INSERT = 0x00


class DeltaIndex:
    """Block index of one source buffer, reusable across many targets."""

    __slots__ = ("source", "blocks")

    def __init__(self, source: bytes) -> None:
        self.source = source
        blocks: Dict[bytes, List[int]] = {}
        for off in range(0, len(source) - BLOCK_SIZE + 1, BLOCK_SIZE):
            bucket = blocks.setdefault(source[off:off + BLOCK_SIZE], [])
            if len(bucket) < MAX_CANDIDATES:
                bucket.append(off)
        self.blocks = blocks


def _common_run(a: bytes, a_off: int, b: bytes, b_off: int) -> int:
    """Length of the common run starting at the two offsets.

    Gallops forward with growing slices, then halves into the first block
    that differs, so the comparison itself runs in C.
    """
    limit = min(len(a) - a_off, len(b) - b_off)
    done, step = 0, 64
    while done < limit:
        n = min(step, limit - done)
        if a[a_off + done:a_off + done + n] == b[b_off + done:b_off + done + n]:
            done += n
            step *= 2
        elif n == 1:
            break
        else:
            limit = done + n
            step = n // 2
    return done


def create_delta(source: bytes, target: bytes,
                 index: Optional[DeltaIndex] = None,
                 max_size: Optional[int] = None) -> bytes:
    """Create a delta that transforms ``source`` into ``target``.

    With ``max_size`` the work stops as soon as the delta is known to be
    larger than that, and ``b""`` is returned.
    """
    out = bytearray(struct.pack(">Q", len(target)))
    pos = 0
    pending = 0
    last = len(target) - BLOCK_SIZE
    if len(source) >= BLOCK_SIZE and last >= 0:
        blocks = (index or DeltaIndex(source)).blocks
        while pos <= last:
            candidates = blocks.get(target[pos:pos + BLOCK_SIZE])
            if candidates is None:
                pos += 1
                if max_size is not None and len(out) + pos - pending > max_size:
                    return b""
                continue
            best_off, best_len = 0, 0
            for off in candidates:
                length = _common_run(source, off, target, pos)
                if length > best_len:
                    best_off, best_len = off, length
            # Grow the match backwards over bytes not emitted yet.
            while pos > pending and best_off > 0 and source[best_off - 1] == target[pos - 1]:
                pos -= 1
                best_off -= 1
                best_len += 1
            if pos > pending:
                out += struct.pack(">BQ", _INSERT, pos - pending)
                out += target[pending:pos]
            out += struct.pack(">BQQ", _COPY, best_off, best_len)
            pos += best_len
            pending = pos

    if pending < len(target):
        out += struct.pack(">BQ", _INSERT, len(target) - pending)
        out += target[pending:]
    if max_size is not None and len(out) > max_size:
        return b""
    return bytes(out)


def apply_delta(source: bytes, delta: bytes) -> bytes:
    """Reconstruct the target by applying ``delta`` to ``source``."""
    if not delta:
        return b""
    if len(delta) < 8:
        raise ValueError("Delta too short")

    target_size = struct.unpack_from(">Q", delta)[0]
    if target_size > MAX_TARGET_SIZE:
        raise ValueError("Delta target size too large")

    out = bytearray()
    idx = 8
    while idx < len(delta):
        cmd = delta[idx]
        idx += 1
        if cmd == _COPY:
            if idx + 16 > len(delta):
                raise ValueError("Delta copy command truncated")
            off, length = struct.unpack_from(">QQ", delta, idx)
            idx += 16
            if off + length > len(source):
                raise ValueError("Delta copy out of bounds of source")
            if len(out) + length > target_size:
                raise ValueError("Delta copy exceeds target size")
            out += source[off:off + length]
        elif cmd == _INSERT:
            if idx + 8 > len(delta):
                raise ValueError("Delta insert command truncated")
            length = struct.unpack_from(">Q", delta, idx)[0]
            idx += 8
            if idx + length > len(delta):
                raise ValueError("Delta insert data truncated")
            if len(out) + length > target_size:
                raise ValueError("Delta insert exceeds target size")
            out += delta[idx:idx + length]
            idx += length
        else:
            raise ValueError(f"Invalid delta command: {cmd}")

    if len(out) != target_size:
        raise ValueError(
            f"Delta application failed: size mismatch (expected {target_size}, got {len(out)})")
    return bytes(out)
