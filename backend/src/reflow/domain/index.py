"""When a key-to-partition index may be trusted, and what a lookup in it means."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum

from reflow.domain.impact.partitions import PartitionSet
from reflow.domain.keys import NORMALIZATION_VERSION


class IndexStatus(StrEnum):
    BUILDING = "BUILDING"
    COMPLETE = "COMPLETE"
    FAILED = "FAILED"


@dataclass(frozen=True)
class IndexMeta:
    index_id: str
    model_id: str
    columns: tuple[str, ...]
    status: IndexStatus
    snapshot_id: int | None
    partition_spec: str
    column_types: Mapping[str, str]
    normalization_version: int


@dataclass(frozen=True)
class TableVersion:
    """The table as it stands at the plan's base catalog hash."""

    snapshot_id: int | None
    partition_spec: str
    column_types: Mapping[str, str]


def index_problem(index: IndexMeta | None, table: TableVersion) -> str | None:
    """Why this index must not be used to narrow impact. None means every condition holds."""
    if index is None:
        return "no key index has been built"
    if index.status is not IndexStatus.COMPLETE:
        return f"the key index is {index.status.value}, not COMPLETE"
    if index.snapshot_id != table.snapshot_id:
        return (
            f"the key index is stale: it describes snapshot {index.snapshot_id}, "
            f"the table is at {table.snapshot_id}"
        )
    if index.partition_spec != table.partition_spec:
        return "the table's partition spec changed after the key index was built"
    for column in index.columns:
        if index.column_types.get(column) != table.column_types.get(column):
            return f"the type of key column '{column}' changed after the key index was built"
    if index.normalization_version != NORMALIZATION_VERSION:
        return "the key index uses an older key normalization"
    return None


@dataclass(frozen=True)
class IndexLookup:
    """Result of asking an index about a set of keys."""

    model_id: str
    columns: tuple[str, ...]
    problem: str | None
    index_id: str | None = None
    snapshot_id: int | None = None
    matches: Mapping[str, PartitionSet] = field(default_factory=dict)
    """Normalized key → partitions it occurs in. Absent keys are absent here."""
    matched_rows: int = 0

    @property
    def usable(self) -> bool:
        return self.problem is None


IndexResolver = Callable[[str, tuple[str, ...], tuple[str, ...]], IndexLookup]
"""(model_id, columns, normalized keys) → lookup, at the plan's base catalog hash."""
