"""Physical facts about a table at one catalog hash, read from Iceberg metadata."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from typing import Protocol

from reflow.domain.impact.partitions import Grain, PartitionSet
from reflow.domain.index import TableVersion


class Provenance(StrEnum):
    MEASURED = "measured"
    METADATA = "metadata-derived"
    CONFIGURED = "configured"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class PartitionStats:
    files: int
    bytes: int
    rows: int


@dataclass(frozen=True)
class TableFacts:
    model_id: str
    grain: Grain
    version: TableVersion
    stats: Mapping[date, PartitionStats]

    @property
    def partitions(self) -> PartitionSet:
        return PartitionSet.from_values(self.grain, self.stats)

    @property
    def rows(self) -> int:
        return sum(s.rows for s in self.stats.values())

    def total(self, partitions: PartitionSet) -> PartitionStats:
        """Partitions that do not exist hold no files, so they contribute nothing."""
        hit = [s for p, s in self.stats.items() if p in partitions]
        return PartitionStats(
            sum(s.files for s in hit), sum(s.bytes for s in hit), sum(s.rows for s in hit)
        )


class TableStatsProvider(Protocol):
    def facts(self, catalog_hash: str) -> dict[str, TableFacts]: ...
