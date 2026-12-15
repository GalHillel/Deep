"""
deep.core.linediff
~~~~~~~~~~~~~~~~~~

Line matching for ``diff`` and three-way merge.

Uses patience diff: lines that occur exactly once in both files are matched
first (their longest increasing subsequence), and the gaps between them are
solved recursively. This is fast, and it avoids aligning unrelated blocks on
blank lines and lone braces.
"""

from __future__ import annotations

from bisect import bisect_left
from difflib import SequenceMatcher
from typing import Dict, List, Optional, Sequence, Tuple

Block = Tuple[int, int, int]  #: (start in a, start in b, length)

#: Gaps without unique lines up to this many pairs get an exact match.
_EXACT_LIMIT = 4_000_000


def split_lines(data: bytes) -> List[bytes]:
    """Split on LF and keep the line ends (CR stays part of the line)."""
    lines = data.split(b"\n")
    last = lines.pop()
    result = [line + b"\n" for line in lines]
    if last:
        result.append(last)
    return result


def is_binary(data: bytes) -> bool:
    """Git's rule: a NUL byte within the first 8000 bytes."""
    return b"\x00" in data[:8000]


def _unique_matches(a: Sequence[bytes], b: Sequence[bytes],
                    alo: int, ahi: int, blo: int, bhi: int) -> List[Tuple[int, int]]:
    """Pairs of lines unique in both ranges, in increasing order in both."""
    in_a: Dict[bytes, Optional[int]] = {}
    for i in range(alo, ahi):
        in_a[a[i]] = None if a[i] in in_a else i
    in_b: Dict[bytes, Optional[int]] = {}
    for j in range(blo, bhi):
        if b[j] in in_a:
            in_b[b[j]] = None if b[j] in in_b else j
    pairs = [(i, in_b[line]) for line, i in in_a.items()
             if i is not None and in_b.get(line) is not None]
    # Longest increasing subsequence over b positions (pairs are in a order).
    tails: List[int] = []
    tail_pair: List[int] = []
    previous = [-1] * len(pairs)
    for k, (_, j) in enumerate(pairs):
        pos = bisect_left(tails, j)
        previous[k] = tail_pair[pos - 1] if pos else -1
        if pos == len(tails):
            tails.append(j)
            tail_pair.append(k)
        else:
            tails[pos] = j
            tail_pair[pos] = k
    chain = []
    k = tail_pair[-1] if tail_pair else -1
    while k >= 0:
        chain.append(pairs[k])
        k = previous[k]
    return chain[::-1]


def matching_blocks(a: Sequence[bytes], b: Sequence[bytes]) -> List[Block]:
    """Maximal equal blocks in order, ending with ``(len(a), len(b), 0)``."""
    found: List[Block] = []
    stack = [(0, len(a), 0, len(b))]
    while stack:
        alo, ahi, blo, bhi = stack.pop()
        start = alo
        while alo < ahi and blo < bhi and a[alo] == b[blo]:
            alo += 1
            blo += 1
        if alo > start:
            found.append((start, blo - (alo - start), alo - start))
        end = ahi
        while alo < ahi and blo < bhi and a[ahi - 1] == b[bhi - 1]:
            ahi -= 1
            bhi -= 1
        if end > ahi:
            found.append((ahi, bhi, end - ahi))
        if alo == ahi or blo == bhi:
            continue
        anchors = _unique_matches(a, b, alo, ahi, blo, bhi)
        if anchors:
            for i, j in anchors:
                stack.append((alo, i, blo, j))
                found.append((i, j, 1))
                alo, blo = i + 1, j + 1
            stack.append((alo, ahi, blo, bhi))
        else:
            exact = (ahi - alo) * (bhi - blo) <= _EXACT_LIMIT
            matcher = SequenceMatcher(None, a[alo:ahi], b[blo:bhi], autojunk=not exact)
            found += [(alo + i, blo + j, n) for i, j, n in matcher.get_matching_blocks() if n]
    found.sort()
    blocks: List[Block] = []
    for i, j, n in found:
        if blocks and blocks[-1][0] + blocks[-1][2] == i and blocks[-1][1] + blocks[-1][2] == j:
            blocks[-1] = (blocks[-1][0], blocks[-1][1], blocks[-1][2] + n)
        else:
            blocks.append((i, j, n))
    blocks.append((len(a), len(b), 0))
    return blocks


def opcodes(a: Sequence[bytes], b: Sequence[bytes]) -> List[Tuple[str, int, int, int, int]]:
    """Like :meth:`difflib.SequenceMatcher.get_opcodes`."""
    result = []
    i = j = 0
    for ai, bj, n in matching_blocks(a, b):
        if i < ai and j < bj:
            result.append(("replace", i, ai, j, bj))
        elif i < ai:
            result.append(("delete", i, ai, j, bj))
        elif j < bj:
            result.append(("insert", i, ai, j, bj))
        if n:
            result.append(("equal", ai, ai + n, bj, bj + n))
        i, j = ai + n, bj + n
    return result


def unified_hunks(old: bytes, new: bytes, context: int = 3) -> List[bytes]:
    """Hunk lines of a unified diff that ``git apply`` and ``patch`` accept."""
    a, b = split_lines(old), split_lines(new)
    ops = opcodes(a, b)
    groups: List[list] = []
    group: list = []
    for tag, i1, i2, j1, j2 in ops:
        if tag == "equal":
            if not group:
                i1, j1 = max(i1, i2 - context), max(j1, j2 - context)
                group = [(tag, i1, i2, j1, j2)]
            elif i2 - i1 > 2 * context:
                group.append((tag, i1, i1 + context, j1, j1 + context))
                groups.append(group)
                group = [(tag, i2 - context, i2, j2 - context, j2)]
            else:
                group.append((tag, i1, i2, j1, j2))
        else:
            group.append((tag, i1, i2, j1, j2))
    if group and any(op[0] != "equal" for op in group):
        tag, i1, i2, j1, j2 = group[-1]
        if tag == "equal":
            group[-1] = (tag, i1, min(i2, i1 + context), j1, min(j2, j1 + context))
        groups.append(group)

    def span(start: int, stop: int) -> str:
        length = stop - start
        first = start + 1 if length else start
        return str(first) if length == 1 else f"{first},{length}"

    out: List[bytes] = []

    def emit(prefix: bytes, line: bytes) -> None:
        if line.endswith(b"\n"):
            out.append(prefix + line)
        else:
            out.append(prefix + line + b"\n\\ No newline at end of file\n")

    for group in groups:
        if all(op[0] == "equal" for op in group):
            continue
        out.append(f"@@ -{span(group[0][1], group[-1][2])} +{span(group[0][3], group[-1][4])} @@\n".encode())
        for tag, i1, i2, j1, j2 in group:
            if tag == "equal":
                for line in a[i1:i2]:
                    emit(b" ", line)
                continue
            for line in a[i1:i2]:
                emit(b"-", line)
            for line in b[j1:j2]:
                emit(b"+", line)
    return out


# ── Three-way merge ──────────────────────────────────────────────────

def merge3(base: bytes, ours: bytes, theirs: bytes,
           our_label: str = "OURS", their_label: str = "THEIRS") -> Tuple[bytes, int]:
    """Merge two changes of one text file (diff3).

    Returns the merged content and the number of conflicts. Each conflict is
    marked with ``<<<<<<<``, ``=======`` and ``>>>>>>>`` lines.
    """
    o, a, b = split_lines(base), split_lines(ours), split_lines(theirs)
    in_a = _position_map(o, a)
    in_b = _position_map(o, b)
    out: List[bytes] = []
    conflicts = 0

    def settle(o_part: list, a_part: list, b_part: list) -> None:
        nonlocal conflicts
        if a_part == b_part or b_part == o_part:
            out.extend(a_part)
            return
        if a_part == o_part:
            out.extend(b_part)
            return
        # Lines both sides changed in the same way are not in dispute.
        head = 0
        while head < min(len(a_part), len(b_part)) and a_part[head] == b_part[head]:
            head += 1
        tail = 0
        while (tail < min(len(a_part), len(b_part)) - head
               and a_part[-1 - tail] == b_part[-1 - tail]):
            tail += 1
        out.extend(a_part[:head])
        newline = b"\r\n" if (a_part or b_part or o)[0].endswith(b"\r\n") else b"\n"

        def block(lines: list) -> None:
            out.extend(lines)
            if lines and not lines[-1].endswith(b"\n"):
                out.append(newline)

        out.append(b"<<<<<<< " + our_label.encode() + newline)
        block(a_part[head:len(a_part) - tail])
        out.append(b"=======" + newline)
        block(b_part[head:len(b_part) - tail])
        out.append(b">>>>>>> " + their_label.encode() + newline)
        if tail:
            out.extend(a_part[-tail:])
        conflicts += 1

    i = ai = bi = 0
    n = len(o)
    while True:
        # Lines of the base that both sides kept, directly following.
        while i < n and in_a[i] == ai and in_b[i] == bi:
            out.append(o[i])
            i, ai, bi = i + 1, ai + 1, bi + 1
        if i == n and ai == len(a) and bi == len(b):
            return b"".join(out), conflicts
        # Next base line that both sides kept ends the changed region.
        k = i
        while k < n and (in_a[k] is None or in_b[k] is None):
            k += 1
        a_end = in_a[k] if k < n else len(a)
        b_end = in_b[k] if k < n else len(b)
        settle(o[i:k], a[ai:a_end], b[bi:b_end])
        i, ai, bi = k, a_end, b_end


def _position_map(base: List[bytes], side: List[bytes]) -> List[Optional[int]]:
    """For every base line, its position in ``side`` or ``None``."""
    result: List[Optional[int]] = [None] * len(base)
    for i, j, n in matching_blocks(base, side):
        for k in range(n):
            result[i + k] = j + k
    return result
