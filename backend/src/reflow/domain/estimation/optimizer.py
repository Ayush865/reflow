"""Choose how to rebuild each model: selected partitions, one wider range, or the whole table.

The formula (docs/COST_MODEL.md), evaluated over the exact tasks the executor would run:

    seconds = tasks x startup
            + bytes_read / read_throughput
            + max(bytes_written, parallelism x largest_partition) / write_throughput
            + (files_read + files_written) x per_file
            + partitions_written x per_partition

The `max` is the skew term: one partition is written by one core, so a dominant partition cannot be
spread over the others. Reads are summed per task, because neighbouring tasks of a rolling window
each re-read their overlap. One task can replace scattered partitions, but only up to
`max_ranges_per_task` separate runs of them, so a badly scattered write needs more tasks. That is
when one wider range, or the whole table in a single overwrite, can be cheaper.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from statistics import median

from pydantic import BaseModel, ConfigDict, Field

from reflow.domain.estimation.facts import PartitionStats, Provenance, TableFacts
from reflow.domain.impact.partitions import Grain, PartitionSet
from reflow.domain.planning.planner import ModelImpact, ReadRequirement, read_requirements
from reflow.registry.manifest import ModelSpec


class Strategy(StrEnum):
    SELECTIVE = "SELECTIVE_PARTITION_RECOMPUTE"
    RANGE = "PARTITION_RANGE_RECOMPUTE"
    FULL = "FULL_TABLE_RECOMPUTE"


class ResourceProfile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    version: int = 1
    name: str
    read_throughput_bytes_per_second: float = Field(gt=0)
    write_throughput_bytes_per_second: float = Field(gt=0)
    startup_seconds_per_task: float = Field(ge=0)
    seconds_per_file: float = Field(ge=0)
    seconds_per_partition: float = Field(ge=0)
    parallelism: int = Field(ge=1)
    safety_margin: float = Field(ge=0, lt=1)
    """A wider strategy must beat the narrowest valid one by this fraction to be chosen."""
    max_partitions_per_task: int = Field(ge=1)
    max_ranges_per_task: int = Field(default=10, ge=1)
    """Scattered partitions share one overwrite, but its predicate is kept this short."""
    hourly_rate: float | None = Field(default=None, gt=0)
    currency: str = "USD"


@dataclass(frozen=True)
class StrategyEstimate:
    strategy: Strategy
    valid: bool
    invalid_reason: str | None
    write: PartitionSet
    tasks: tuple[PartitionSet, ...]
    reads: tuple[ReadRequirement, ...]
    read: PartitionStats | None
    written: PartitionStats | None
    seconds: float | None
    unscaled_seconds: float | None
    """Before applying history. Actual durations are compared to this to learn the next ratio."""
    size_provenance: Provenance
    duration_provenance: Provenance
    notes: tuple[str, ...]
    measured_runs: int = 0
    """How many earlier runs the duration was scaled by."""


@dataclass(frozen=True)
class StrategyDecision:
    model_id: str
    selected: Strategy
    rationale: str
    estimates: tuple[StrategyEstimate, ...]

    @property
    def chosen(self) -> StrategyEstimate:
        return next(e for e in self.estimates if e.strategy is self.selected)


def choose_strategy(
    model: ModelSpec,
    impact: ModelImpact,
    facts: Mapping[str, TableFacts],
    profile: ResourceProfile,
    observed_ratios: Sequence[float] = (),
) -> StrategyDecision:
    """Deterministic. `observed_ratios` are past actual/estimated durations of this model."""
    known = {m: f.partitions for m, f in facts.items()}
    everything = impact.write.union(impact.known)
    unpartitioned = model.partition_type is Grain.NONE
    whole = "the table is unpartitioned, so the whole table is the only partition"
    refresh = "the impact covers the whole table, so nothing narrower is safe"

    def invalid(narrow: bool) -> str | None:
        if unpartitioned:
            return whole
        if narrow and impact.full_refresh:
            return refresh
        return None

    candidates = [
        (Strategy.SELECTIVE, impact.write, invalid(narrow=True)),
        (Strategy.RANGE, impact.write.hull(), invalid(narrow=True)),
        (Strategy.FULL, everything, None),
    ]
    estimates = tuple(
        _estimate(s, w, bad, model, facts, known, profile, observed_ratios)
        for s, w, bad in candidates
    )
    selected, rationale = _decide(estimates, profile.safety_margin)
    return StrategyDecision(model.model_id, selected, rationale, estimates)


def _estimate(
    strategy: Strategy,
    write: PartitionSet,
    invalid_reason: str | None,
    model: ModelSpec,
    facts: Mapping[str, TableFacts],
    known: Mapping[str, PartitionSet],
    profile: ResourceProfile,
    observed_ratios: Sequence[float],
) -> StrategyEstimate:
    # A full rebuild is one atomic overwrite; anything else checkpoints per chunk.
    tasks = (
        (write,)
        if strategy is Strategy.FULL
        else tuple(write.chunks(profile.max_partitions_per_task, profile.max_ranges_per_task))
    )
    notes: list[str] = []

    files = size = rows = 0
    for task in tasks:
        for need in read_requirements(model, task, known):
            part = facts[need.upstream].total(need.partitions)
            files, size, rows = files + part.files, size + part.bytes, rows + part.rows
    read = PartitionStats(files, size, rows)

    written, largest = _estimate_output(facts[model.model_id], write, notes)
    seconds: float | None = None
    unscaled: float | None = None
    provenance = Provenance.UNKNOWN
    if written is not None:
        moved = max(written.bytes, profile.parallelism * largest)
        seconds = (
            len(tasks) * profile.startup_seconds_per_task
            + read.bytes / profile.read_throughput_bytes_per_second
            + moved / profile.write_throughput_bytes_per_second
            + (read.files + written.files) * profile.seconds_per_file
            + len(write) * profile.seconds_per_partition
        )
        unscaled = round(seconds, 3)
        provenance = Provenance.CONFIGURED
        notes.append(f"Throughput and overheads come from the '{profile.name}' profile.")
        if observed_ratios:
            ratio = median(observed_ratios)
            seconds *= ratio
            provenance = Provenance.MEASURED
            notes.append(
                f"Scaled by {ratio:.2f}, the median actual/estimated ratio of the last "
                f"{len(observed_ratios)} run(s) of this model."
            )
    return StrategyEstimate(
        strategy=strategy,
        valid=invalid_reason is None,
        invalid_reason=invalid_reason,
        write=write,
        tasks=tasks,
        reads=read_requirements(model, write, known),
        read=read,
        written=written,
        seconds=None if seconds is None else round(seconds, 3),
        unscaled_seconds=unscaled,
        size_provenance=Provenance.METADATA if written else Provenance.UNKNOWN,
        duration_provenance=provenance,
        notes=tuple(notes),
        measured_runs=len(observed_ratios) if provenance is Provenance.MEASURED else 0,
    )


def _estimate_output(
    table: TableFacts, write: PartitionSet, notes: list[str]
) -> tuple[PartitionStats | None, int]:
    """Assume a rebuilt partition is the size of the one it replaces."""
    if not table.stats:
        notes.append("Output size is unknown: the table has no existing partitions to compare to.")
        return None, 0
    existing = table.total(write)
    largest = max((s.bytes for p, s in table.stats.items() if p in write), default=0)
    new = len(write.difference(table.partitions))
    if not new:
        return existing, largest
    count = len(table.stats)
    everything = table.total(table.partitions)
    notes.append(f"{new} new partition(s) assumed to be the average size of the existing {count}.")
    average = everything.bytes // count
    return PartitionStats(
        existing.files + new * max(1, everything.files // count),
        existing.bytes + new * average,
        existing.rows + new * (everything.rows // count),
    ), max(largest, average)


def _decide(estimates: tuple[StrategyEstimate, ...], margin: float) -> tuple[Strategy, str]:
    valid = [e for e in estimates if e.valid]
    narrowest = valid[0]
    if len(valid) == 1:
        return narrowest.strategy, f"Only valid strategy: {estimates[0].invalid_reason}."
    if any(e.seconds is None for e in valid):
        return narrowest.strategy, (
            "Costs could not be compared because a size is unknown, so the narrowest valid "
            "strategy was chosen."
        )
    base = narrowest.seconds or 0.0
    # min() keeps the first of equals, and candidates are ordered narrowest first.
    best = min(valid, key=lambda e: e.seconds or 0.0)
    best_seconds = best.seconds or 0.0
    if best is narrowest:
        return narrowest.strategy, (
            f"Narrowest valid strategy and the cheapest estimate ({base:.1f}s)."
        )
    if best_seconds <= base * (1 - margin):
        return best.strategy, (
            f"Estimated {best_seconds:.1f}s against {base:.1f}s for {narrowest.strategy.value}: "
            f"more than the {margin:.0%} safety margin, despite rewriting "
            f"{len(best.write)} partitions instead of {len(narrowest.write)}."
        )
    return narrowest.strategy, (
        f"{best.strategy.value} is estimated at {best_seconds:.1f}s against {base:.1f}s, within "
        f"the {margin:.0%} safety margin, so the strategy that rewrites less was kept."
    )
