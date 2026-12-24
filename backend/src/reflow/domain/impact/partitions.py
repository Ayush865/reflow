"""Interval algebra over partition values.

A partition value is stored as an integer ordinal at a declared grain, so a thirty-year range
costs two integers instead of eleven thousand dates. Every range is inclusive at both ends.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import date, timedelta
from enum import StrEnum

from reflow.domain.errors import InvalidPartitionError


class Grain(StrEnum):
    DAY = "date"
    WEEK = "week"
    MONTH = "month"
    QUARTER = "quarter"
    NONE = "unpartitioned"
    """The table is one partition. Its only value is `WHOLE_TABLE`."""


WHOLE_TABLE = date(1, 1, 1)
WHOLE_TABLE_LABEL = "*"


def bucket_start(value: date, grain: Grain) -> date:
    """First day of the bucket containing `value`. Weeks start on Monday (ISO 8601)."""
    match grain:
        case Grain.DAY:
            return value
        case Grain.WEEK:
            return value - timedelta(days=value.weekday())
        case Grain.MONTH:
            return value.replace(day=1)
        case Grain.QUARTER:
            return date(value.year, 3 * ((value.month - 1) // 3) + 1, 1)
        case Grain.NONE:
            return WHOLE_TABLE


def to_ordinal(value: date, grain: Grain) -> int:
    if value != bucket_start(value, grain):
        raise InvalidPartitionError(
            f"{value.isoformat()} is not a {grain.value} partition; "
            f"use the first day, {bucket_start(value, grain).isoformat()}.",
            value=value.isoformat(),
        )
    match grain:
        case Grain.DAY:
            return value.toordinal()
        case Grain.WEEK:
            return value.toordinal() // 7
        case Grain.MONTH:
            return value.year * 12 + (value.month - 1)
        case Grain.QUARTER:
            return value.year * 4 + (value.month - 1) // 3
        case Grain.NONE:
            return 0


def from_ordinal(ordinal: int, grain: Grain) -> date:
    match grain:
        case Grain.DAY:
            return date.fromordinal(ordinal)
        case Grain.WEEK:
            return date.fromordinal(ordinal * 7 + 1)  # ordinal 1 (0001-01-01) is a Monday
        case Grain.MONTH:
            return date(ordinal // 12, ordinal % 12 + 1, 1)
        case Grain.QUARTER:
            return date(ordinal // 4, ordinal % 4 * 3 + 1, 1)
        case Grain.NONE:
            return WHOLE_TABLE


def bucket_end(start: date, grain: Grain) -> date:
    """Last day of the bucket starting at `start`."""
    return from_ordinal(to_ordinal(start, grain) + 1, grain) - timedelta(days=1)


def label(value: date, grain: Grain) -> str:
    return WHOLE_TABLE_LABEL if grain is Grain.NONE else value.isoformat()


def parse_partition(value: str | date, grain: Grain) -> date:
    if grain is Grain.NONE:
        if value in (WHOLE_TABLE_LABEL, WHOLE_TABLE):
            return WHOLE_TABLE
        raise InvalidPartitionError(
            f"The table is unpartitioned; its only partition is '{WHOLE_TABLE_LABEL}'."
        )
    if isinstance(value, str):
        try:
            value = date.fromisoformat(value)
        except ValueError as exc:
            raise InvalidPartitionError(
                f"'{value}' is not a valid ISO date (YYYY-MM-DD).", value=value
            ) from exc
    to_ordinal(value, grain)
    return value


@dataclass(frozen=True, slots=True)
class PartitionSet:
    """Sorted, disjoint, non-adjacent inclusive ranges at one grain."""

    grain: Grain
    ranges: tuple[tuple[int, int], ...] = ()

    @classmethod
    def of_ordinals(cls, grain: Grain, ranges: Iterable[tuple[int, int]]) -> PartitionSet:
        merged: list[tuple[int, int]] = []
        for start, end in sorted(ranges):
            if start > end:
                raise InvalidPartitionError("Range start is after its end.")
            if merged and start <= merged[-1][1] + 1:
                merged[-1] = (merged[-1][0], max(merged[-1][1], end))
            else:
                merged.append((start, end))
        return cls(grain, tuple(merged))

    @classmethod
    def from_range(cls, grain: Grain, start: str | date, end: str | date) -> PartitionSet:
        first, last = parse_partition(start, grain), parse_partition(end, grain)
        if first > last:
            raise InvalidPartitionError(
                f"Range start {first} is after its end {last}.",
                start=first.isoformat(),
                end=last.isoformat(),
            )
        return cls(grain, ((to_ordinal(first, grain), to_ordinal(last, grain)),))

    @classmethod
    def from_values(cls, grain: Grain, values: Iterable[date]) -> PartitionSet:
        ordinals = (to_ordinal(v, grain) for v in values)
        return cls.of_ordinals(grain, ((o, o) for o in ordinals))

    @classmethod
    def from_pairs(cls, grain: Grain, pairs: Iterable[tuple[str, str]]) -> PartitionSet:
        """Inverse of `to_pairs`."""
        return cls.of_ordinals(
            grain,
            (
                (
                    to_ordinal(parse_partition(a, grain), grain),
                    to_ordinal(parse_partition(b, grain), grain),
                )
                for a, b in pairs
            ),
        )

    @classmethod
    def whole_table(cls) -> PartitionSet:
        return cls(Grain.NONE, ((0, 0),))

    def __bool__(self) -> bool:
        return bool(self.ranges)

    def __len__(self) -> int:
        return sum(end - start + 1 for start, end in self.ranges)

    def __iter__(self) -> Iterator[date]:
        for start, end in self.ranges:
            for ordinal in range(start, end + 1):
                yield from_ordinal(ordinal, self.grain)

    def __contains__(self, value: date) -> bool:
        ordinal = to_ordinal(value, self.grain)
        return any(start <= ordinal <= end for start, end in self.ranges)

    def _check(self, other: PartitionSet) -> None:
        if self.grain is not other.grain:
            raise InvalidPartitionError(
                f"Cannot combine {self.grain.value} partitions with {other.grain.value} partitions."
            )

    def union(self, other: PartitionSet) -> PartitionSet:
        self._check(other)
        return self.of_ordinals(self.grain, (*self.ranges, *other.ranges))

    def intersect(self, other: PartitionSet) -> PartitionSet:
        self._check(other)
        out: list[tuple[int, int]] = []
        i = j = 0
        while i < len(self.ranges) and j < len(other.ranges):
            a, b = self.ranges[i], other.ranges[j]
            start, end = max(a[0], b[0]), min(a[1], b[1])
            if start <= end:
                out.append((start, end))
            if a[1] < b[1]:
                i += 1
            else:
                j += 1
        return self.of_ordinals(self.grain, out)

    def difference(self, other: PartitionSet) -> PartitionSet:
        self._check(other)
        out: list[tuple[int, int]] = []
        for start, end in self.ranges:
            cursor = start
            for o_start, o_end in other.ranges:
                if o_end < cursor or o_start > end:
                    continue
                if o_start > cursor:
                    out.append((cursor, o_start - 1))
                cursor = o_end + 1
            if cursor <= end:
                out.append((cursor, end))
        return self.of_ordinals(self.grain, out)

    def issubset(self, other: PartitionSet) -> bool:
        return not self.difference(other)

    def shift_ends(self, before: int, after: int) -> PartitionSet:
        """Widen each range by `before` partitions on the left and `after` on the right."""
        return self.of_ordinals(self.grain, ((s - before, e + after) for s, e in self.ranges))

    def up_to(self, last: date) -> PartitionSet:
        limit = to_ordinal(last, self.grain)
        return self.of_ordinals(
            self.grain, ((s, min(e, limit)) for s, e in self.ranges if s <= limit)
        )

    @property
    def first(self) -> date:
        return from_ordinal(self.ranges[0][0], self.grain)

    @property
    def last(self) -> date:
        return from_ordinal(self.ranges[-1][1], self.grain)

    def chunks(self, size: int, max_ranges: int = 1) -> Iterator[PartitionSet]:
        """Split into ordered pieces of at most `size` partitions in at most `max_ranges` runs."""
        if size < 1 or max_ranges < 1:
            raise ValueError("chunk limits must be positive")
        pending: list[tuple[int, int]] = []
        room = size
        for start, end in self.ranges:
            while start <= end:
                if room == 0 or len(pending) == max_ranges:
                    yield PartitionSet(self.grain, tuple(pending))
                    pending, room = [], size
                stop = min(start + room - 1, end)
                pending.append((start, stop))
                room -= stop - start + 1
                start = stop + 1
        if pending:
            yield PartitionSet(self.grain, tuple(pending))

    def hull(self) -> PartitionSet:
        """The single contiguous range spanning every partition in the set."""
        if not self.ranges:
            return self
        return PartitionSet(self.grain, ((self.ranges[0][0], self.ranges[-1][1]),))

    def to_pairs(self) -> list[tuple[str, str]]:
        return [
            (
                label(from_ordinal(s, self.grain), self.grain),
                label(from_ordinal(e, self.grain), self.grain),
            )
            for s, e in self.ranges
        ]

    def describe(self) -> str:
        if not self.ranges:
            return "none"
        if self.grain is Grain.NONE:
            return "whole table"
        return ", ".join(a if a == b else f"{a} → {b}" for a, b in self.to_pairs())
