from datetime import date, timedelta

import pytest
from hypothesis import given
from hypothesis import strategies as st
from pydantic import TypeAdapter, ValidationError

from reflow.domain.errors import InvalidPartitionError, PlanningError
from reflow.domain.impact.partitions import Grain, PartitionSet, bucket_start
from reflow.domain.impact.rules import ImpactRule, affected_outputs, required_inputs

DAY, MONTH = Grain.DAY, Grain.MONTH


def rule(**config):
    return TypeAdapter(ImpactRule).validate_python(config)


def days(*pairs):
    return PartitionSet.from_pairs(DAY, [p if isinstance(p, tuple) else (p, p) for p in pairs])


def months(*pairs):
    return PartitionSet.from_pairs(MONTH, [p if isinstance(p, tuple) else (p, p) for p in pairs])


KNOWN = days(("2026-11-01", "2027-01-31"))
TRAILING_30 = rule(type="ROLLING_WINDOW", window_days=30)


def outputs(r, changed, known=KNOWN):
    return affected_outputs(r, changed, known, "gold.x")


def test_same_partition_maps_to_itself():
    result = outputs(rule(type="SAME_PARTITION"), days("2026-12-01"))
    assert result.partitions == days("2026-12-01")
    assert result.exact


def test_trailing_30_day_window_affects_exactly_30_forward_dates():
    result = outputs(TRAILING_30, days("2026-12-01"))
    assert result.partitions.to_pairs() == [("2026-12-01", "2026-12-30")]
    assert len(result.partitions) == 30


def test_two_changed_days_produce_a_merged_union():
    assert outputs(TRAILING_30, days("2026-12-01", "2026-12-05")).partitions.to_pairs() == [
        ("2026-12-01", "2027-01-03")
    ]


def test_distant_changed_days_stay_disjoint():
    r = rule(type="ROLLING_WINDOW", window_days=3)
    assert outputs(r, days("2026-12-01", "2026-12-20")).partitions.to_pairs() == [
        ("2026-12-01", "2026-12-03"),
        ("2026-12-20", "2026-12-22"),
    ]


def test_window_read_range_is_larger_than_its_write_range_and_looks_backwards():
    write = days(("2026-12-01", "2026-12-30"))
    read = required_inputs(TRAILING_30, write, KNOWN).partitions
    assert read.to_pairs() == [("2026-11-02", "2026-12-30")]
    assert write.issubset(read)
    assert len(read) == 59


def test_lookahead_affects_earlier_outputs():
    r = rule(type="ROLLING_WINDOW", lookback_days=1, lookahead_days=2)
    assert outputs(r, days("2026-12-10")).partitions.to_pairs() == [("2026-12-08", "2026-12-11")]
    assert required_inputs(r, days("2026-12-10"), KNOWN).partitions.to_pairs() == [
        ("2026-12-09", "2026-12-12")
    ]


@pytest.mark.parametrize(
    ("changed", "expected"),
    [
        (("2026-12-15", "2026-12-15"), [("2026-12-01", "2026-12-01")]),
        (("2026-12-31", "2027-01-01"), [("2026-12-01", "2027-01-01")]),
        (("2028-02-29", "2028-02-29"), [("2028-02-01", "2028-02-01")]),
    ],
)
def test_calendar_bucket_selects_only_containing_months(changed, expected):
    r = rule(type="CALENDAR_BUCKET", bucket="month")
    result = outputs(r, days(changed), months(("2026-01-01", "2028-12-01")))
    assert result.partitions.to_pairs() == expected


def test_month_output_reads_every_day_of_a_leap_february():
    r = rule(type="CALENDAR_BUCKET", bucket="month")
    read = required_inputs(r, months("2028-02-01"), KNOWN).partitions
    assert read.to_pairs() == [("2028-02-01", "2028-02-29")]


def test_all_partitions_selects_every_known_output_without_a_warning():
    result = outputs(rule(type="GLOBAL_DEPENDENCY"), days("2026-12-01"))
    assert result.partitions == KNOWN
    assert result.warning is None


def test_unknown_selects_every_known_output_and_warns():
    result = outputs(rule(type="UNKNOWN_OR_UNSUPPORTED"), days("2026-12-01"))
    assert result.partitions == KNOWN
    assert not result.exact
    assert "Widened to all" in result.warning


def test_grain_mismatch_widens_instead_of_returning_nothing():
    result = outputs(rule(type="SAME_PARTITION"), days("2026-12-01"), months("2026-12-01"))
    assert result.partitions == months("2026-12-01")
    assert not result.exact
    assert result.warning


@pytest.mark.parametrize("kind", ["UNKNOWN_OR_UNSUPPORTED", "GLOBAL_DEPENDENCY"])
def test_full_refresh_of_a_table_with_no_known_partitions_is_an_error_not_an_empty_plan(kind):
    with pytest.raises(PlanningError, match="no known partitions"):
        outputs(rule(type=kind), days("2026-12-01"), PartitionSet(DAY))


@pytest.mark.parametrize(
    ("bucket", "changed", "expected", "read"),
    [
        ("week", "2026-12-31", "2026-12-28", ("2026-12-28", "2027-01-03")),
        ("quarter", "2028-02-29", "2028-01-01", ("2028-01-01", "2028-03-31")),
    ],
)
def test_week_and_quarter_buckets(bucket, changed, expected, read):
    r = rule(type="CALENDAR_BUCKET", bucket=bucket)
    known = PartitionSet.from_range(Grain(bucket), expected, expected)
    result = outputs(r, days(changed), known)
    assert result.partitions.to_pairs() == [(expected, expected)]
    assert required_inputs(r, result.partitions, KNOWN).partitions.to_pairs() == [read]


def test_unpartitioned_table_is_a_single_named_partition():
    whole = PartitionSet.whole_table()
    assert len(whole) == 1
    assert whole.to_pairs() == [("*", "*")]
    assert PartitionSet.from_range(Grain.NONE, "*", "*") == whole
    with pytest.raises(InvalidPartitionError, match="unpartitioned"):
        PartitionSet.from_range(Grain.NONE, "2026-01-01", "2026-01-01")


def test_key_rule_without_keys_widens():
    r = rule(
        type="KEY_FILTERED_JOIN",
        join={"via_model": "s.f", "upstream_columns": ["k"], "via_columns": ["k"]},
    )
    result = outputs(r, PartitionSet.whole_table())
    assert result.partitions == KNOWN
    assert not result.exact


@pytest.mark.parametrize(
    "bad",
    [
        {"type": "ROLLING_WINDOW", "window_days": 0},
        {"type": "ROLLING_WINDOW"},
        {"type": "ROLLING_WINDOW", "window_days": 3, "lookback_days": 2},
        {"type": "CALENDAR_BUCKET", "bucket": "fortnight"},
        {"type": "telepathy"},
        {"type": "SAME_PARTITION", "window_days": 3},
    ],
)
def test_invalid_rule_config_is_rejected(bad):
    with pytest.raises(ValidationError):
        rule(**bad)


def test_window_crosses_leap_day_and_year_boundary():
    r = rule(type="ROLLING_WINDOW", window_days=3)
    assert outputs(r, days("2028-02-28")).partitions.to_pairs() == [("2028-02-28", "2028-03-01")]
    assert outputs(r, days("2027-02-28")).partitions.to_pairs() == [("2027-02-28", "2027-03-02")]
    assert outputs(r, days("2026-12-31")).partitions.to_pairs() == [("2026-12-31", "2027-01-02")]


def test_inverted_and_malformed_ranges_are_rejected():
    with pytest.raises(InvalidPartitionError, match="after its end"):
        PartitionSet.from_range(DAY, "2026-12-02", "2026-12-01")
    with pytest.raises(InvalidPartitionError, match="valid ISO date"):
        PartitionSet.from_range(DAY, "2027-02-29", "2027-03-01")
    with pytest.raises(InvalidPartitionError, match="month partition"):
        PartitionSet.from_range(MONTH, "2026-12-02", "2026-12-02")


day_sets = st.lists(
    st.tuples(st.integers(740000, 740200), st.integers(0, 20)), min_size=1, max_size=6
).map(lambda xs: PartitionSet.of_ordinals(DAY, [(a, a + n) for a, n in xs]))


@given(changed=day_sets, lookback=st.integers(0, 40), lookahead=st.integers(0, 40))
def test_window_impact_matches_brute_force(changed, lookback, lookahead):
    """T is affected iff its declared read window touches a changed input: no more, no less."""
    r = rule(type="ROLLING_WINDOW", lookback_days=lookback, lookahead_days=lookahead)
    changed_days = set(changed)
    lo, hi = changed.first - timedelta(days=90), changed.last + timedelta(days=90)
    expected = {
        t
        for t in (lo + timedelta(days=i) for i in range((hi - lo).days + 1))
        if any(t + timedelta(days=k) in changed_days for k in range(-lookback, lookahead + 1))
    }
    assert set(outputs(r, changed).partitions) == expected


@given(a=day_sets, b=day_sets)
def test_set_algebra_matches_python_sets(a, b):
    sa, sb = set(a), set(b)
    assert set(a.union(b)) == sa | sb
    assert set(a.intersect(b)) == sa & sb
    assert set(a.difference(b)) == sa - sb
    assert len(a) == len(sa)
    assert a.issubset(a.union(b))


@given(grain=st.sampled_from([Grain.WEEK, MONTH, Grain.QUARTER]), changed=day_sets)
def test_bucket_reads_contain_every_changed_day(grain, changed):
    """required(affected(x)) ⊇ x for every calendar grain."""
    r = rule(type="CALENDAR_BUCKET", bucket=grain.value)
    known = PartitionSet.from_range(
        grain, bucket_start(changed.first, grain), bucket_start(changed.last, grain)
    )
    affected = outputs(r, changed, known).partitions
    assert set(affected) == {bucket_start(d, grain) for d in changed}
    assert changed.issubset(required_inputs(r, affected, KNOWN).partitions)


@given(a=day_sets, size=st.integers(1, 9), runs=st.integers(1, 4))
def test_chunks_partition_the_set(a, size, runs):
    pieces = list(a.chunks(size, runs))
    assert all(0 < len(p) <= size and len(p.ranges) <= runs for p in pieces)
    assert [d for p in pieces for d in p] == list(a)


def test_ranges_are_not_materialised():
    huge = PartitionSet.from_range(DAY, date(1, 1, 1), date(9000, 1, 1))
    assert len(huge) > 3_000_000
    assert len(huge.ranges) == 1
