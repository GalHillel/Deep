"""
deep.storage.commit_graph
~~~~~~~~~~~~~~~~~~~~~~~~~

History graph file (``DHGX``): parents, date and generation of every commit
in one table, so walks need not inflate commit objects.

A generation number is one more than the highest generation among the
parents. An ancestor always has a lower one, which lets reachability checks
stop early.

Layout: an 8 byte header, a chunk table (``ID, offset u64``), then chunks:
``OIDF`` fan-out, ``OIDL`` sorted commit IDs, ``CDAT`` 40 byte records
(tree ID, parent 1, parent 2, generation, timestamp) and ``EDGE`` with the
further parents of octopus merges.
"""

from __future__ import annotations

import bisect
import struct
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from deep.utils.utils import AtomicWriter

HISTORY_GRAPH_SIGNATURE = b"DHGX"
HISTORY_GRAPH_VERSION = 2  # version 1 files could lack parents

CHUNK_ID_OID_FANOUT = b"OIDF"
CHUNK_ID_OID_LOOKUP = b"OIDL"
CHUNK_ID_COMMIT_DATA = b"CDAT"
CHUNK_ID_EXTRA_PARENTS = b"EDGE"
_CHUNK_END = b"\x00\x00\x00\x00"

HISTORY_GRAPH_FILE = "objects/info/history-graph"

_RECORD = struct.Struct(">20sIIIQ")
_NO_PARENT = 0xFFFFFFFF
_MORE_PARENTS = 0x80000000  #: parent 2 is an EDGE offset; marks the last edge


class DeepHistoryGraph:
    """Reader and writer for the history graph of one repository."""

    def __init__(self, dg_dir: Path):
        self.dg_dir = dg_dir
        self.graph_path = dg_dir / HISTORY_GRAPH_FILE
        self._oids: List[bytes] = []
        self._fanout: List[int] = [0] * 256
        self._commit_data: bytes = b""
        self._extra_parents: List[int] = []
        self._loaded = False

    def load(self) -> bool:
        """Load the file. False if it is missing or damaged (it is only a cache)."""
        try:
            data = self.graph_path.read_bytes()
        except OSError:
            return False
        try:
            if data[:4] != HISTORY_GRAPH_SIGNATURE or data[4] != HISTORY_GRAPH_VERSION:
                return False
            chunks = {}
            # The stored chunk count excludes the terminator entry.
            for i in range(data[6] + 1):
                chunk_id, offset = struct.unpack_from(">4sQ", data, 8 + i * 12)
                chunks[chunk_id] = offset
            end = chunks.get(_CHUNK_END, len(data))
            fanout = list(struct.unpack_from(">256I", data, chunks[CHUNK_ID_OID_FANOUT]))
            total = fanout[255]
            start = chunks[CHUNK_ID_OID_LOOKUP]
            table = data[start:start + total * 20]
            start = chunks[CHUNK_ID_COMMIT_DATA]
            commit_data = data[start:start + total * _RECORD.size]
            if len(table) != total * 20 or len(commit_data) != total * _RECORD.size:
                return False
            extra: List[int] = []
            if CHUNK_ID_EXTRA_PARENTS in chunks:
                edges = data[chunks[CHUNK_ID_EXTRA_PARENTS]:end]
                extra = list(struct.unpack(f">{len(edges) // 4}I", edges))
        except (struct.error, IndexError, KeyError):
            return False
        self._fanout = fanout
        self._oids = [table[i:i + 20] for i in range(0, len(table), 20)]
        self._commit_data = commit_data
        self._extra_parents = extra
        self._loaded = True
        return True

    def get_commit_index(self, sha: str) -> Optional[int]:
        """Position of a commit, or None if the graph does not cover it."""
        if not self._loaded:
            return None
        oid = bytes.fromhex(sha)
        low = self._fanout[oid[0] - 1] if oid[0] else 0
        high = self._fanout[oid[0]]
        i = bisect.bisect_left(self._oids, oid, low, high)
        return i if i < high and self._oids[i] == oid else None

    def get_commit_info(self, idx: int) -> Optional[Tuple[str, List[int], int, int]]:
        """``(tree ID, parent positions, generation, timestamp)``."""
        if not self._loaded or not 0 <= idx < len(self._oids):
            return None
        tree, p1, p2, generation, timestamp = _RECORD.unpack_from(self._commit_data, idx * _RECORD.size)
        parents = [p1] if p1 != _NO_PARENT else []
        if p2 != _NO_PARENT:
            if p2 & _MORE_PARENTS:
                i = p2 & ~_MORE_PARENTS
                while True:
                    edge = self._extra_parents[i]
                    parents.append(edge & ~_MORE_PARENTS)
                    if edge & _MORE_PARENTS:
                        break
                    i += 1
            else:
                parents.append(p2)
        return tree.hex(), parents, generation, timestamp

    def get_generation(self, sha: str) -> Optional[int]:
        idx = self.get_commit_index(sha)
        info = self.get_commit_info(idx) if idx is not None else None
        return info[2] if info else None

    def sha_at(self, idx: int) -> Optional[str]:
        if not self._loaded or not 0 <= idx < len(self._oids):
            return None
        return self._oids[idx].hex()

    def write(self, commits: List[Any], generations: Dict[str, int]) -> None:
        """Write the graph. Each commit's parents must be in ``commits`` too."""
        ordered = sorted(((c.sha, c) for c in commits), key=lambda item: item[0])
        position = {sha: i for i, (sha, _) in enumerate(ordered)}
        oids = [bytes.fromhex(sha) for sha, _ in ordered]
        counts = [0] * 256
        for oid in oids:
            counts[oid[0]] += 1
        fanout, total = [], 0
        for n in counts:
            total += n
            fanout.append(total)

        records = bytearray()
        edges: List[int] = []
        for sha, commit in ordered:
            parents = [position[p] for p in commit.parent_shas]
            p1 = parents[0] if parents else _NO_PARENT
            p2 = _NO_PARENT
            if len(parents) == 2:
                p2 = parents[1]
            elif len(parents) > 2:
                p2 = _MORE_PARENTS | len(edges)
                edges.extend(parents[1:])
                edges[-1] |= _MORE_PARENTS
            records += _RECORD.pack(bytes.fromhex(commit.tree_sha), p1, p2,
                                    generations.get(sha, 0), max(commit.commit_time, 0))

        chunks = [(CHUNK_ID_OID_FANOUT, struct.pack(">256I", *fanout)),
                  (CHUNK_ID_OID_LOOKUP, b"".join(oids)),
                  (CHUNK_ID_COMMIT_DATA, bytes(records))]
        if edges:
            chunks.append((CHUNK_ID_EXTRA_PARENTS, struct.pack(f">{len(edges)}I", *edges)))
        out = bytearray(HISTORY_GRAPH_SIGNATURE + bytes([HISTORY_GRAPH_VERSION, 1, len(chunks), 0]))
        offset = 8 + (len(chunks) + 1) * 12
        for chunk_id, body in chunks:
            out += struct.pack(">4sQ", chunk_id, offset)
            offset += len(body)
        out += struct.pack(">4sQ", _CHUNK_END, offset)
        for _, body in chunks:
            out += body
        with AtomicWriter(self.graph_path) as f:
            f.write(bytes(out))


def build_history_graph(dg_dir: Path) -> int:
    """Index every commit whose full history is present; return how many."""
    from deep.storage import odb
    from deep.storage.objects import Commit, parse_object

    objects_dir = dg_dir / "objects"
    commits: Dict[str, Commit] = {}
    for sha in odb.all_object_shas(objects_dir):
        try:
            obj_type, content = odb.read_raw(objects_dir, sha)
            if obj_type == "commit":
                commits[sha] = parse_object(obj_type, content)
        except (FileNotFoundError, ValueError):
            continue

    generations: Dict[str, int] = {}
    incomplete = set()
    for start in commits:
        stack = [start]
        while stack:
            sha = stack[-1]
            if sha in generations or sha in incomplete:
                stack.pop()
                continue
            parents = commits[sha].parent_shas
            if any(p not in commits or p in incomplete for p in parents):
                incomplete.add(sha)  # shallow or damaged history
                stack.pop()
                continue
            pending = [p for p in parents if p not in generations]
            if pending:
                stack.extend(pending)
            else:
                generations[sha] = 1 + max((generations[p] for p in parents), default=0)
                stack.pop()
    if not generations:
        return 0
    DeepHistoryGraph(dg_dir).write([commits[s] for s in generations], generations)
    return len(generations)
