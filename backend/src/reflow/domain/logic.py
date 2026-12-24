"""Which logic version defines each partition of a model.

A logic change can be scoped to part of history ("the fee began on 29 November"). From then on the
table legitimately mixes versions, and anything that rebuilds it, including the correctness oracle,
must apply the right version to each partition. A single "active version" cannot express that.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from reflow.domain.impact.partitions import Grain, PartitionSet


@dataclass(frozen=True)
class LogicTimeline:
    default: int
    overrides: tuple[tuple[int, PartitionSet], ...] = ()
    """Later entries win over earlier ones, and all win over `default`."""

    def resolve(self, partitions: PartitionSet) -> list[tuple[int, PartitionSet]]:
        """Split `partitions` by version. The pieces are disjoint and cover the input."""
        out: dict[int, PartitionSet] = {}
        rest = partitions
        for version, scope in reversed(self.overrides):
            hit = rest.intersect(scope)
            if hit:
                out[version] = out.get(version, PartitionSet(hit.grain)).union(hit)
                rest = rest.difference(hit)
        if rest:
            out[self.default] = out.get(self.default, PartitionSet(rest.grain)).union(rest)
        return sorted(out.items())

    def apply(self, version: int, scope: PartitionSet | None) -> LogicTimeline:
        """`scope=None` means all of history, which also discards earlier overrides."""
        if scope is None:
            return LogicTimeline(version)
        return LogicTimeline(self.default, (*self.overrides, (version, scope)))

    @property
    def newest(self) -> int:
        return self.overrides[-1][0] if self.overrides else self.default

    def to_json(self) -> dict[str, Any]:
        return {
            "default": self.default,
            "overrides": [{"version": v, "partitions": s.to_pairs()} for v, s in self.overrides],
        }

    @classmethod
    def from_json(cls, data: dict[str, Any], grain: Grain) -> LogicTimeline:
        return cls(
            data["default"],
            tuple(
                (o["version"], PartitionSet.from_pairs(grain, o["partitions"]))
                for o in data["overrides"]
            ),
        )
