"""A small typed DAG: deterministic topological order and readable cycle diagnostics."""

from __future__ import annotations

import heapq
from collections.abc import Iterable, Mapping

from reflow.domain.errors import CycleError, ManifestError


class Dag:
    def __init__(self, upstreams: Mapping[str, Iterable[str]]) -> None:
        self._up = {node: tuple(sorted(set(ups))) for node, ups in upstreams.items()}
        self._down: dict[str, list[str]] = {node: [] for node in self._up}
        for node, ups in self._up.items():
            for up in ups:
                if up not in self._up:
                    raise ManifestError(
                        f"{node} depends on '{up}', which is not registered.",
                        model_id=node,
                        missing=up,
                    )
                self._down[up].append(node)
        self.order = self._topological_order()

    def _topological_order(self) -> tuple[str, ...]:
        pending = {node: len(ups) for node, ups in self._up.items()}
        ready = [node for node, count in pending.items() if count == 0]
        heapq.heapify(ready)
        order: list[str] = []
        while ready:
            node = heapq.heappop(ready)
            order.append(node)
            for down in self._down[node]:
                pending[down] -= 1
                if pending[down] == 0:
                    heapq.heappush(ready, down)
        if len(order) != len(self._up):
            cycle = self._find_cycle({n for n, count in pending.items() if count})
            raise CycleError(f"Model graph has a cycle: {' → '.join(cycle)}", cycle=cycle)
        return tuple(order)

    def _find_cycle(self, stuck: set[str]) -> list[str]:
        # Every stuck node has a stuck upstream, so walking upstream must revisit a node.
        node, path = min(stuck), list[str]()
        while node not in path:
            path.append(node)
            node = next(up for up in self._up[node] if up in stuck)
        return [node, *reversed(path[path.index(node) :])]

    def upstream(self, node: str) -> tuple[str, ...]:
        return self._up[node]

    def downstream(self, node: str) -> tuple[str, ...]:
        return tuple(sorted(self._down[node]))

    def descendants(self, node: str) -> set[str]:
        seen: set[str] = set()
        stack = [node]
        while stack:
            for down in self._down[stack.pop()]:
                if down not in seen:
                    seen.add(down)
                    stack.append(down)
        return seen

    def related(self, node: str) -> set[str]:
        """The whole lineage of `node`: everything connected to it, in either direction."""
        seen = {node}
        stack = [node]
        while stack:
            current = stack.pop()
            for other in (*self._up[current], *self._down[current]):
                if other not in seen:
                    seen.add(other)
                    stack.append(other)
        return seen
