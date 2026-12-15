"""
deep.core.dag
~~~~~~~~~~~~~

Walks over the commit graph: ancestry, merge bases, log order.

All walks are iterative, so history depth is limited by memory and not by
Python's recursion limit. Parents and dates come from the history graph file
(``deep commit-graph write``) when it covers a commit, else from the object.
"""

from __future__ import annotations

import heapq
from itertools import count
from pathlib import Path
from typing import Dict, Iterable, Iterator, List, Optional, Set, Tuple

from deep.storage import odb
from deep.storage.objects import Commit, parse_object, read_shallow

_LEFT, _RIGHT, _STALE, _RESULT = 1, 2, 4, 8


class CommitDag:
    """Cached access to the parents and dates of commits."""

    def __init__(self, dg_dir: Path):
        from deep.storage.commit_graph import DeepHistoryGraph
        self.objects_dir = dg_dir / "objects"
        self._shallow = read_shallow(dg_dir)
        self._info: Dict[str, Tuple[List[str], int]] = {}
        graph = DeepHistoryGraph(dg_dir)
        self._graph = graph if not self._shallow and graph.load() else None

    def _load(self, sha: str) -> Tuple[List[str], int]:
        info = self._info.get(sha)
        if info is None:
            info = self._from_graph(sha) or self._from_object(sha)
            self._info[sha] = info
        return info

    def _from_graph(self, sha: str) -> Optional[Tuple[List[str], int]]:
        if self._graph is None:
            return None
        index = self._graph.get_commit_index(sha)
        record = self._graph.get_commit_info(index) if index is not None else None
        if record is None:
            return None
        _, parents, _, timestamp = record
        return [self._graph.sha_at(p) for p in parents], timestamp

    def _from_object(self, sha: str) -> Tuple[List[str], int]:
        obj_type, content = odb.read_raw(self.objects_dir, sha)
        if obj_type != "commit":
            raise ValueError(f"{sha} is a {obj_type}, not a commit")
        commit = parse_object(obj_type, content)
        assert isinstance(commit, Commit)
        parents = [] if sha in self._shallow else list(commit.parent_shas)
        return parents, commit.commit_time

    def parents(self, sha: str) -> List[str]:
        return self._load(sha)[0]

    def date(self, sha: str) -> int:
        return self._load(sha)[1]

    # ── Walks ────────────────────────────────────────────────────────

    def walk(self, starts: Iterable[str], exclude: Iterable[str] = ()) -> Iterator[str]:
        """Yield commits newest first; a commit always precedes its parents.

        History that is missing (interrupted fetch, damage) ends that line of
        the walk instead of failing, so ``log`` still shows the rest.
        """
        hidden = self.ancestors(exclude) if exclude else set()
        order = count()
        heap: List[Tuple[int, int, str]] = []
        seen: Set[str] = set()

        def push(sha: str) -> None:
            if sha in seen or sha in hidden:
                return
            seen.add(sha)
            try:
                date = self.date(sha)
            except (FileNotFoundError, ValueError):
                date = 0
            heapq.heappush(heap, (-date, next(order), sha))

        for sha in starts:
            push(sha)
        while heap:
            _, _, sha = heapq.heappop(heap)
            yield sha
            try:
                parents = self.parents(sha)
            except (FileNotFoundError, ValueError):
                continue
            for parent in parents:
                push(parent)

    def ancestors(self, starts: Iterable[str]) -> Set[str]:
        """The commits themselves and everything reachable from them."""
        seen: Set[str] = set()
        stack = list(starts)
        while stack:
            sha = stack.pop()
            if sha in seen:
                continue
            seen.add(sha)
            try:
                stack.extend(self.parents(sha))
            except (FileNotFoundError, ValueError):
                continue
        return seen

    def is_ancestor(self, ancestor: str, tip: str) -> bool:
        """Whether ``ancestor`` is reachable from ``tip`` (or equal to it)."""
        if ancestor == tip:
            return True
        floor = self._graph.get_generation(ancestor) if self._graph else None
        seen = {tip}
        stack = [tip]
        while stack:
            sha = stack.pop()
            if floor is not None:
                # Generations strictly grow from parent to child.
                generation = self._graph.get_generation(sha)
                if generation is not None and generation <= floor:
                    continue
            try:
                parents = self.parents(sha)
            except (FileNotFoundError, ValueError):
                continue
            for parent in parents:
                if parent == ancestor:
                    return True
                if parent not in seen:
                    seen.add(parent)
                    stack.append(parent)
        return False

    def _paint(self, left: str, right: str) -> Dict[str, int]:
        """Mark commits reachable from each side, newest first.

        Stops once only commits reachable from both sides are left, so the
        cost follows the divergence of the branches and not the whole history.
        """
        flags: Dict[str, int] = {}
        order = count()
        heap: List[Tuple[int, int, str]] = []
        queued: Dict[str, int] = {}
        live: Set[str] = set()  # queued and not below a common ancestor

        def push(sha: str, mark: int) -> None:
            old = flags.get(sha, 0)
            if old & mark == mark:
                return
            flags[sha] = old | mark
            try:
                date = self.date(sha)
            except (FileNotFoundError, ValueError):
                date = 0
            queued[sha] = queued.get(sha, 0) + 1
            if flags[sha] & _STALE:
                live.discard(sha)
            else:
                live.add(sha)
            heapq.heappush(heap, (-date, next(order), sha))

        push(left, _LEFT)
        push(right, _RIGHT)
        while live:
            _, _, sha = heapq.heappop(heap)
            queued[sha] -= 1
            if not queued[sha]:
                live.discard(sha)
            mark = flags[sha] & (_LEFT | _RIGHT | _STALE)
            if mark == _LEFT | _RIGHT:
                flags[sha] |= _RESULT
                mark |= _STALE
            try:
                parents = self.parents(sha)
            except (FileNotFoundError, ValueError):
                continue
            for parent in parents:
                push(parent, mark)
        return flags

    def merge_bases(self, left: str, right: str) -> List[str]:
        """All best common ancestors, newest first; empty if unrelated.

        Criss-cross merges have more than one.
        """
        if left == right:
            return [left]
        flags = self._paint(left, right)
        found = [s for s, f in flags.items() if f & _RESULT and not f & _STALE]
        if len(found) > 1:
            found = [s for s in found
                     if not any(s != other and self.is_ancestor(s, other) for other in found)]
        return sorted(found, key=lambda s: (-self.date(s), s))

    def ahead_behind(self, left: str, right: str) -> Tuple[int, int]:
        """How many commits each side has that the other does not."""
        if left == right:
            return 0, 0
        flags = self._paint(left, right)
        both = _LEFT | _RIGHT
        # Equal timestamps can leave a shared commit marked by one side only.
        stack = [s for s, f in flags.items() if f & both == both]
        while stack:
            try:
                parents = self.parents(stack.pop())
            except (FileNotFoundError, ValueError):
                continue
            for parent in parents:
                if parent in flags and flags[parent] & both != both:
                    flags[parent] |= both
                    stack.append(parent)
        sides = [f & both for f in flags.values()]
        return sides.count(_LEFT), sides.count(_RIGHT)
