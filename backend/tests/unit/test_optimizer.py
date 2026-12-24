from dataclasses import replace
from datetime import timedelta

import pytest

from reflow.domain.estimation.facts import PartitionStats, Provenance, TableFacts
from reflow.domain.estimation.optimizer import ResourceProfile, Strategy, choose_strategy
from reflow.domain.impact.partitions import PartitionSet
from reflow.domain.index import TableVersion
from tests.unit.test_planner import DAILY, ROLLING, analyze, partition_fix, region_fix  # noqa: F401

MB = 1_000_000
PROFILE = ResourceProfile(
    name="test",
    read_throughput_bytes_per_second=100 * MB,
    write_throughput_bytes_per_second=10 * MB,
    startup_seconds_per_task=1,
    seconds_per_file=0,
    seconds_per_partition=0,
    parallelism=1,
    safety_margin=0.2,
    max_partitions_per_task=31,
)


@pytest.fixture
def facts(registry, known):
    def build(size=10 * MB):
        return {
            m: TableFacts(
                m,
                parts.grain,
                TableVersion(1, "spec", registry.models[m].column_types),
                {p: PartitionStats(1, size, 1000) for p in parts},
            )
            for m, parts in known.items()
        }

    return build


def decide(registry, analysis, model_id, facts, profile=PROFILE, ratios=()):
    return choose_strategy(
        registry.models[model_id], analysis.model(model_id), facts, profile, ratios
    )


def test_selective_wins_when_partitions_are_large(analyze, registry, facts):  # noqa: F811
    d = decide(registry, analyze(region_fix("C101")), DAILY, facts())
    assert d.selected is Strategy.SELECTIVE
    assert [len(e.write) for e in d.estimates] == [3, 20, 91]
    selective, ranged, full = (e.seconds for e in d.estimates)
    assert selective < ranged < full
    # Scattered days share one task: 1s startup + 3 order partitions and the dimension + 3 written
    assert len(d.estimates[0].tasks) == 1
    assert selective == pytest.approx(1 + 4 * 0.1 + 3 * 1.0)


def every_nth_day(analyze, n, days):  # noqa: F811
    m = analyze(region_fix("C101")).model(DAILY)
    dates = [m.known.first + timedelta(days=i) for i in range(0, days, n)]
    return replace(m, write=PartitionSet.from_values(m.known.grain, dates))


def test_range_wins_when_small_partitions_are_badly_scattered(analyze, registry, facts):  # noqa: F811
    spread = every_nth_day(analyze, 2, 31)  # 16 separate days: two tasks, against one for a range
    d = choose_strategy(registry.models[DAILY], spread, facts(size=1000), PROFILE)
    assert [len(e.tasks) for e in d.estimates] == [2, 1, 1]
    assert d.selected is Strategy.RANGE
    assert "safety margin" in d.rationale
    assert spread.write.issubset(d.chosen.write)


def test_full_table_wins_when_scattered_partitions_span_the_table(analyze, registry, facts):  # noqa: F811
    spread = every_nth_day(analyze, 3, 91)
    d = choose_strategy(registry.models[DAILY], spread, facts(size=1000), PROFILE)
    assert d.selected is Strategy.FULL


def test_savings_inside_the_margin_keep_the_narrower_strategy(analyze, registry, facts):  # noqa: F811
    cautious = PROFILE.model_copy(update={"safety_margin": 0.9})
    spread = every_nth_day(analyze, 2, 31)
    d = choose_strategy(registry.models[DAILY], spread, facts(size=1000), cautious)
    assert d.selected is Strategy.SELECTIVE
    assert "rewrites less" in d.rationale


def test_invalid_strategies_lose_however_cheap(analyze, registry, facts, known):  # noqa: F811
    from tests.unit.conftest import FakeIndex

    a = analyze(region_fix("C101"), resolve_index=FakeIndex({}, problem="stale"))
    d = decide(registry, a, DAILY, facts(size=1))
    assert d.selected is Strategy.FULL
    assert [e.valid for e in d.estimates] == [False, False, True]
    assert "nothing narrower is safe" in d.rationale
    assert d.chosen.write == known[DAILY]


def test_every_strategy_covers_the_write_set(analyze, registry, facts):  # noqa: F811
    a = analyze(partition_fix())
    for m in (DAILY, ROLLING):
        for e in decide(registry, a, m, facts()).estimates:
            assert a.model(m).write.issubset(e.write)
            assert sum(len(t) for t in e.tasks) == len(e.write)


def test_overlapping_window_reads_are_counted_per_task(analyze, registry, facts):  # noqa: F811
    small = PROFILE.model_copy(update={"max_partitions_per_task": 10})
    d = decide(registry, analyze(partition_fix()), ROLLING, facts(), small)
    # 3 tasks of 10 outputs, each reading 39 days
    assert len(d.estimates[0].tasks) == 3
    assert d.estimates[0].read.files == 3 * 39


def test_unknown_output_size_is_reported_not_invented(analyze, registry, facts):  # noqa: F811
    f = facts()
    f[DAILY] = replace(f[DAILY], stats={})
    d = decide(registry, analyze(region_fix("C101")), DAILY, f)
    assert d.chosen.seconds is None
    assert d.chosen.size_provenance is Provenance.UNKNOWN
    assert d.selected is Strategy.SELECTIVE


def test_history_scales_duration_and_changes_its_provenance(analyze, registry, facts):  # noqa: F811
    a = analyze(region_fix("C101"))
    plain = decide(registry, a, DAILY, facts()).chosen
    tuned = decide(registry, a, DAILY, facts(), ratios=(1.0, 2.0, 9.0)).chosen
    assert plain.duration_provenance is Provenance.CONFIGURED
    assert tuned.duration_provenance is Provenance.MEASURED
    assert tuned.seconds == pytest.approx(plain.seconds * 2)


def test_skewed_partition_dominates_the_write_estimate(analyze, registry, facts):  # noqa: F811
    f = facts()
    wide = PROFILE.model_copy(update={"parallelism": 4})
    a = analyze(region_fix("C101"))
    even = decide(registry, a, DAILY, f, wide).chosen.seconds
    big = {**f[DAILY].stats, a.model(DAILY).write.first: PartitionStats(1, 28 * MB, 1000)}
    small = {
        p: PartitionStats(1, MB, 1000)
        for p in a.model(DAILY).write
        if p != a.model(DAILY).write.first
    }
    f[DAILY] = replace(f[DAILY], stats={**big, **small})  # same 30 MB in total
    assert decide(registry, a, DAILY, f, wide).chosen.seconds > even


def test_decision_is_deterministic(analyze, registry, facts):  # noqa: F811
    a = analyze(region_fix("C101"))
    assert decide(registry, a, DAILY, facts()) == decide(registry, a, DAILY, facts())
