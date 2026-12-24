"""Partition-impact rules: the declared contract between an upstream and a downstream model.

Each rule answers two *different* questions, and conflating them is the classic backfill bug:

* `affected_outputs` - input partitions changed; which output partitions may now be wrong?
* `required_inputs`  - these outputs will be rebuilt; which input partitions must be read?

For a trailing 30-day window they point in opposite directions. See docs/IMPACT_SEMANTICS.md.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from reflow.domain.errors import PlanningError
from reflow.domain.impact.partitions import (
    Grain,
    PartitionSet,
    bucket_end,
    bucket_start,
    from_ordinal,
    to_ordinal,
)

MAX_WINDOW_DAYS = 3660
_CALENDAR = (Grain.WEEK, Grain.MONTH, Grain.QUARTER)


class _Rule(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class SamePartition(_Rule):
    type: Literal["SAME_PARTITION"]


class RollingWindow(_Rule):
    """Output `T` reads inputs `[T-lookback_days, T+lookahead_days]`, inclusive.

    `window_days: 30` is shorthand for a trailing window that includes T: lookback 29, lookahead 0.
    """

    type: Literal["ROLLING_WINDOW"]
    window_days: int | None = Field(default=None, ge=1, le=MAX_WINDOW_DAYS)
    lookback_days: int | None = Field(default=None, ge=0, le=MAX_WINDOW_DAYS)
    lookahead_days: int | None = Field(default=None, ge=0, le=MAX_WINDOW_DAYS)

    @model_validator(mode="after")
    def _one_form(self) -> RollingWindow:
        offsets = self.lookback_days is not None or self.lookahead_days is not None
        if (self.window_days is not None) == offsets:
            raise ValueError("declare either window_days, or lookback_days/lookahead_days")
        return self

    @property
    def lookback(self) -> int:
        return self.window_days - 1 if self.window_days is not None else self.lookback_days or 0

    @property
    def lookahead(self) -> int:
        return self.lookahead_days or 0


class CalendarBucket(_Rule):
    type: Literal["CALENDAR_BUCKET"]
    bucket: Literal["week", "month", "quarter"]


PartitionRule = Annotated[
    SamePartition | RollingWindow | CalendarBucket, Field(discriminator="type")
]


class JoinSpec(_Rule):
    """Equi-join `upstream.upstream_columns[i] = via_model.via_columns[i]` for every i."""

    via_model: str
    upstream_columns: list[str] = Field(min_length=1)
    via_columns: list[str] = Field(min_length=1)

    @model_validator(mode="after")
    def _paired(self) -> JoinSpec:
        if len(self.upstream_columns) != len(self.via_columns):
            raise ValueError("upstream_columns and via_columns must have the same length")
        if len(set(self.upstream_columns)) != len(self.upstream_columns):
            raise ValueError("upstream_columns contains a duplicate")
        return self


class KeyFilteredJoin(_Rule):
    """Affected outputs are exactly the fact partitions that contain a changed key."""

    type: Literal["KEY_FILTERED_JOIN"]
    join: JoinSpec


class KeyFilteredJoinThenPartition(_Rule):
    """As above, then mapped through a second, partition-level rule."""

    type: Literal["KEY_FILTERED_JOIN_THEN_PARTITION"]
    join: JoinSpec
    then: PartitionRule


class GlobalDependency(_Rule):
    type: Literal["GLOBAL_DEPENDENCY"]


class UnknownOrUnsupported(_Rule):
    type: Literal["UNKNOWN_OR_UNSUPPORTED"]
    note: str | None = None


ImpactRule = Annotated[
    SamePartition
    | RollingWindow
    | CalendarBucket
    | KeyFilteredJoin
    | KeyFilteredJoinThenPartition
    | GlobalDependency
    | UnknownOrUnsupported,
    Field(discriminator="type"),
]
KeyRule = KeyFilteredJoin | KeyFilteredJoinThenPartition


@dataclass(frozen=True, slots=True)
class RuleResult:
    partitions: PartitionSet
    exact: bool
    """True when exact under the declared contract, False when conservatively widened."""
    calculation: str
    warning: str | None = None


def partition_step(rule: ImpactRule) -> SamePartition | RollingWindow | CalendarBucket | None:
    """The partition-to-partition part of a rule, if it has one."""
    if isinstance(rule, SamePartition | RollingWindow | CalendarBucket):
        return rule
    if isinstance(rule, KeyFilteredJoin):
        return SamePartition(type="SAME_PARTITION")
    if isinstance(rule, KeyFilteredJoinThenPartition):
        return rule.then
    return None


def grain_problem(rule: ImpactRule, upstream: Grain, downstream: Grain) -> str | None:
    """Why this partition-level rule cannot connect these grains, or None when it can."""
    if isinstance(rule, CalendarBucket):
        if upstream is Grain.DAY and downstream.value == rule.bucket:
            return None
        return f"CALENDAR_BUCKET({rule.bucket}) maps date partitions to {rule.bucket} partitions"
    if isinstance(rule, RollingWindow) and (upstream, downstream) != (Grain.DAY, Grain.DAY):
        return "ROLLING_WINDOW is defined in days and needs date partitions on both sides"
    if isinstance(rule, SamePartition) and upstream is not downstream:
        return "SAME_PARTITION needs the same partition type on both sides"
    return None


def widen(known_outputs: PartitionSet, downstream_id: str, why: str) -> RuleResult:
    """The conservative fallback: everything, loudly."""
    everything = _everything(known_outputs, downstream_id)
    return RuleResult(
        everything,
        False,
        f"Impact cannot be bounded: {why}. All {len(everything)} known partitions selected.",
        f"{downstream_id}: {why}. Widened to all {len(everything)} known partitions "
        "instead of guessing.",
    )


def _everything(known: PartitionSet, model_id: str) -> PartitionSet:
    if not known:
        raise PlanningError(
            f"{model_id} must be fully refreshed, but it has no known partitions to select. "
            "Build the table once before planning a recomputation through it.",
            model_id=model_id,
        )
    return known


def affected_outputs(
    rule: ImpactRule, changed: PartitionSet, known_outputs: PartitionSet, downstream_id: str
) -> RuleResult:
    """Outputs invalidated by `changed` input partitions.

    Key-filtered rules need a changed key set and an index, which the planner resolves. Reaching
    here with one means only partitions are known to have changed, so any key may be affected.
    """
    if isinstance(rule, GlobalDependency):
        everything = _everything(known_outputs, downstream_id)
        return RuleResult(
            everything,
            True,
            f"Any upstream change affects every output partition ({len(everything)} known).",
        )
    if isinstance(rule, UnknownOrUnsupported):
        return widen(
            known_outputs, downstream_id, rule.note or "no supported semantics are declared"
        )
    if isinstance(rule, KeyFilteredJoin | KeyFilteredJoinThenPartition):
        return widen(known_outputs, downstream_id, "the changed keys of this join are not known")
    return map_partitions(rule, changed, known_outputs, downstream_id)


def map_partitions(
    rule: SamePartition | RollingWindow | CalendarBucket,
    changed: PartitionSet,
    known_outputs: PartitionSet,
    downstream_id: str,
) -> RuleResult:
    problem = grain_problem(rule, changed.grain, known_outputs.grain)
    if problem:
        return widen(known_outputs, downstream_id, problem)
    if isinstance(rule, SamePartition):
        return RuleResult(changed, True, f"Output D = input D: {changed.describe()}")
    if isinstance(rule, CalendarBucket):
        out = known_outputs.grain
        buckets = PartitionSet.of_ordinals(
            out,
            (
                (
                    to_ordinal(bucket_start(from_ordinal(s, Grain.DAY), out), out),
                    to_ordinal(bucket_start(from_ordinal(e, Grain.DAY), out), out),
                )
                for s, e in changed.ranges
            ),
        )
        return RuleResult(
            buckets,
            True,
            f"Containing {rule.bucket} of {changed.describe()} = {buckets.describe()}",
        )
    outputs = changed.shift_ends(before=rule.lookahead, after=rule.lookback)
    return RuleResult(
        outputs,
        True,
        f"Output T reads inputs [T-{rule.lookback}, T+{rule.lookahead}], so input D affects "
        f"outputs [D-{rule.lookahead}, D+{rule.lookback}]: "
        f"{changed.describe()} ⇒ {outputs.describe()}",
    )


def required_inputs(
    rule: ImpactRule, outputs: PartitionSet, known_inputs: PartitionSet
) -> RuleResult:
    """Input partitions that must be read to rebuild `outputs` completely."""
    if isinstance(rule, KeyFilteredJoin | KeyFilteredJoinThenPartition):
        # Whole output partitions are rebuilt, so every key in them is needed.
        return RuleResult(
            known_inputs,
            True,
            "The whole dimension is read: each output partition is rebuilt for every key in it.",
        )
    if isinstance(rule, GlobalDependency | UnknownOrUnsupported) or grain_problem(
        rule, known_inputs.grain, outputs.grain
    ):
        return RuleResult(
            known_inputs,
            isinstance(rule, GlobalDependency),
            f"Every known input partition is read ({len(known_inputs)}).",
        )
    if isinstance(rule, SamePartition):
        return RuleResult(outputs, True, f"Input D = output D: {outputs.describe()}")
    if isinstance(rule, CalendarBucket):
        grain = outputs.grain
        days = PartitionSet.of_ordinals(
            Grain.DAY,
            (
                (
                    from_ordinal(s, grain).toordinal(),
                    bucket_end(from_ordinal(e, grain), grain).toordinal(),
                )
                for s, e in outputs.ranges
            ),
        )
        return RuleResult(days, True, f"Every day of {outputs.describe()}: {days.describe()}")
    inputs = outputs.shift_ends(before=rule.lookback, after=rule.lookahead)
    return RuleResult(
        inputs,
        True,
        f"Output T reads inputs [T-{rule.lookback}, T+{rule.lookahead}]: "
        f"{outputs.describe()} needs {inputs.describe()}",
    )
