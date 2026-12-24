from dataclasses import replace
from datetime import date

import pytest
from pydantic import ValidationError

from reflow.domain.changes import ChangeRequest, InvalidChangeError
from reflow.domain.errors import InvalidPartitionError, NotFoundError, PlanningError
from reflow.domain.impact.partitions import Grain, PartitionSet
from reflow.domain.impact.rules import affected_outputs
from reflow.domain.keys import InvalidKeyError
from reflow.domain.planning.planner import Confidence, PlanningMode, analyze_impact
from reflow.registry.loader import build_registry, parse_manifest
from tests.unit.conftest import FakeIndex

ORDERS, CUSTOMERS = "silver.orders", "silver.customers"
DAILY = "gold.daily_customer_revenue"
ROLLING = "gold.customer_revenue_30d"
MONTHLY = "gold.monthly_region_revenue"


def partition_fix(model=ORDERS, start="2026-10-10", end=None, **kw):
    kw.setdefault("change_type", "SOURCE_PARTITION_CORRECTION")
    return ChangeRequest(
        source_model=model,
        reason="fix refunds",
        changed_partitions=[{"start": start, "end": end or start}],
        **kw,
    )


def region_fix(*customers, **kw):
    kw.setdefault("changed_columns", ["region"])
    return ChangeRequest(
        change_type="DIMENSION_ATTRIBUTE_CORRECTION",
        source_model=CUSTOMERS,
        reason="region was wrong",
        changed_keys=[{"customer_id": c} for c in customers or ("C101",)],
        **kw,
    )


def logic_change(**kw):
    return ChangeRequest(
        change_type="TRANSFORMATION_LOGIC_CHANGE",
        source_model=DAILY,
        reason="processing fee",
        target_logic_version=2,
        **kw,
    )


@pytest.fixture
def analyze(registry, known, index):
    def run(change, **kw):
        kw.setdefault("resolve_index", index)
        return analyze_impact(
            change, kw.pop("registry", registry), kw.pop("known", known), base_hash="h1", **kw
        )

    return run


def writes(analysis):
    return {m.model_id: m.write.to_pairs() for m in analysis.models if m.recompute}


# --- scenario A: join-aware correction --------------------------


def test_customer_correction_selects_only_dates_holding_that_customer(analyze):
    a = analyze(region_fix("C101"))
    assert writes(a) == {
        DAILY: [
            ("2026-10-01", "2026-10-01"),
            ("2026-10-05", "2026-10-05"),
            ("2026-10-20", "2026-10-20"),
        ],
        ROLLING: [("2026-10-01", "2026-11-18")],
        MONTHLY: [("2026-10-01", "2026-10-01")],
    }
    assert [len(a.model(m).write) for m in (DAILY, ROLLING, MONTHLY)] == [3, 49, 1]
    assert a.confidence is Confidence.EXACT_WITHIN_CONTRACT
    assert a.warnings == ()


def test_selected_partitions_are_complete_and_the_whole_dimension_is_read(analyze):
    reads = {r.upstream: r for r in analyze(region_fix("C101")).model(DAILY).reads}
    assert reads[ORDERS].partitions == analyze(region_fix("C101")).model(DAILY).write
    assert reads[CUSTOMERS].partitions == PartitionSet.whole_table()
    assert "every key in it" in reads[CUSTOMERS].calculation


def test_rolling_read_set_extends_before_the_first_write(analyze):
    (read,) = analyze(region_fix("C101")).model(ROLLING).reads
    assert read.partitions.to_pairs() == [("2026-09-02", "2026-11-18")]


def test_multiple_keys_union_without_duplicates(analyze):
    daily = analyze(region_fix("C101", "C102", "C101")).model(DAILY)
    assert [d.isoformat() for d in daily.write] == [
        "2026-10-01",
        "2026-10-05",
        "2026-10-20",
        "2026-11-02",
    ]


def test_absent_key_with_a_valid_index_means_no_work_and_says_why(analyze):
    a = analyze(region_fix("C999"))
    assert not a.has_work
    assert a.confidence is Confidence.EXACT_WITHIN_CONTRACT
    (trace,) = a.unaffected
    assert "none of the 1 changed key(s) occurs in silver.orders" in trace.calculation


def test_partly_absent_keys_are_counted(analyze):
    (trace,) = analyze(region_fix("C101", "C999")).model(DAILY).traces
    assert "1 key(s) do not occur" in trace.calculation


@pytest.mark.parametrize("problem", ["the key index is stale: ...", "no key index has been built"])
def test_unusable_index_widens_everything_and_never_narrows(analyze, known, problem):
    a = analyze(region_fix("C101"), resolve_index=FakeIndex({}, problem=problem))
    for m in (DAILY, ROLLING, MONTHLY):
        assert a.model(m).write == known[m]
        assert not a.model(m).exact
    assert a.confidence is Confidence.CONSERVATIVE
    assert any(problem in w for w in a.warnings)


def test_stale_index_plan_is_a_superset_of_the_valid_one(analyze):
    exact = analyze(region_fix("C101"))
    wide = analyze(region_fix("C101"), resolve_index=FakeIndex({}, problem="stale"))
    for m in exact.models:
        assert m.write.issubset(wide.model(m.model_id).write)


def test_unused_attribute_has_no_impact(analyze):
    a = analyze(region_fix("C101", changed_columns=["customer_tier"]))
    assert not a.has_work
    assert "customer_tier" in a.unaffected[0].calculation


def test_one_used_attribute_among_several_still_counts(analyze):
    a = analyze(region_fix("C101", changed_columns=["customer_tier", "region"]))
    assert len(a.model(DAILY).write) == 3


def test_partition_correction_of_the_dimension_has_no_keys_so_it_widens(analyze, known):
    a = analyze(partition_fix(CUSTOMERS, "*"))
    assert a.model(DAILY).write == known[DAILY]
    assert a.confidence is Confidence.CONSERVATIVE


def account_merge(source, **kw):
    kw.setdefault("change_type", "BUSINESS_KEY_CORRECTION")
    return ChangeRequest(
        source_model=source,
        reason="merged accounts",
        changed_keys=[{"customer_id": "C101"}, {"customer_id": "C102"}],
        **kw,
    )


def test_key_correction_on_a_partitioned_source_uses_its_own_index(analyze):
    a = analyze(account_merge("bronze.orders_raw"))
    assert len(a.model(ORDERS).write) == 4
    assert a.confidence is Confidence.EXACT_WITHIN_CONTRACT


@pytest.mark.parametrize(
    ("change", "why"),
    [
        # Bronze may hold rows for these customers on days that silver does not have yet.
        (account_merge(ORDERS), "the output to be corrected"),
        # A row that moved from one day to another left no trace in the index of today's table.
        (
            account_merge(
                "bronze.orders_raw",
                change_type="DIMENSION_ATTRIBUTE_CORRECTION",
                changed_columns=["order_date"],
            ),
            "moved rows between partitions",
        ),
    ],
)
def test_an_index_that_cannot_show_every_touched_partition_is_not_used(analyze, known, change, why):
    a = analyze(change)
    assert a.model(ORDERS).write == known[ORDERS]
    assert a.confidence is Confidence.CONSERVATIVE
    assert any(why in w for w in a.warnings)


def test_effective_from_does_not_narrow_a_key_correction(analyze):
    a = analyze(region_fix("C101", effective_from=date(2026, 10, 15)))
    assert len(a.model(DAILY).write) == 3
    assert any("effective_from was not used" in w for w in a.warnings)


def test_changed_keys_on_other_columns_widen(analyze, known):
    change = ChangeRequest(
        change_type="BUSINESS_KEY_CORRECTION",
        source_model=CUSTOMERS,
        reason="by region",
        changed_keys=[{"region": "Kolkata"}],
    )
    a = analyze(change)
    assert a.model(DAILY).write == known[DAILY]
    assert any("the join uses" in w for w in a.warnings)


# --- scenario B: partitions and windows -------------------------


def test_source_partition_correction(analyze):
    a = analyze(partition_fix())
    assert writes(a) == {
        ORDERS: [("2026-10-10", "2026-10-10")],
        DAILY: [("2026-10-10", "2026-10-10")],
        ROLLING: [("2026-10-10", "2026-11-08")],
        MONTHLY: [("2026-10-01", "2026-10-01")],
    }
    (read,) = a.model(ROLLING).reads
    assert (len(a.model(ROLLING).write), len(read.partitions)) == (30, 59)


def test_partitions_past_the_horizon_are_deferred_not_dropped(analyze):
    rolling = analyze(partition_fix(start="2026-11-20")).model(ROLLING)
    assert rolling.contract.to_pairs() == [("2026-11-20", "2026-12-19")]
    assert rolling.write.to_pairs() == [("2026-11-20", "2026-11-30")]
    assert rolling.deferred.to_pairs() == [("2026-12-01", "2026-12-19")]


def test_late_data_propagates_from_the_business_date(analyze):
    change = partition_fix("bronze.orders_raw", change_type="LATE_ARRIVING_DATA")
    a = analyze(change)
    assert not a.model("bronze.orders_raw").recompute
    assert a.model(ORDERS).write.to_pairs() == [("2026-10-10", "2026-10-10")]
    assert "Business dates" in a.root_scope


def test_partition_missing_from_production_is_called_out(analyze):
    a = analyze(partition_fix(start="2026-12-02"))
    assert a.model(ORDERS).write.to_pairs() == [("2026-12-02", "2026-12-02")]
    assert any("does not exist in production yet" in w for w in a.warnings)


# --- scenario C: logic changes ----------------------------------


def test_logic_change_defaults_to_all_history(analyze, known):
    a = analyze(logic_change())
    assert a.model(DAILY).write == known[DAILY]
    assert a.model(ROLLING).write == known[ROLLING]
    assert a.model(ROLLING).deferred.to_pairs() == [("2026-12-01", "2026-12-29")]
    assert a.logic[DAILY].default == 2
    assert ORDERS not in writes(a)


def test_logic_scope_can_be_narrowed_with_a_reason(analyze):
    scope = {"type": "FROM_EFFECTIVE_DATE", "effective_from": "2026-11-29"}
    a = analyze(logic_change(scope_override={"scope": scope, "reason": "fee began on 29 November"}))
    assert a.model(DAILY).write.to_pairs() == [("2026-11-29", "2026-11-30")]
    assert "override" in a.root_scope
    everything = a.model(DAILY).known
    assert [(v, p.to_pairs()) for v, p in a.logic[DAILY].resolve(everything)] == [
        (1, [("2026-09-01", "2026-11-28")]),
        (2, [("2026-11-29", "2026-11-30")]),
    ]
    with pytest.raises(ValidationError, match="reason"):
        logic_change(scope_override={"scope": scope, "reason": ""})


def test_a_bounded_logic_change_stays_bounded_afterwards(analyze):
    scope = {"type": "EXPLICIT_PARTITION_RANGE", "start": "2026-11-20", "end": "2026-11-25"}
    a = analyze(logic_change(scope_override={"scope": scope, "reason": "a six day promotion"}))
    assert a.model(DAILY).write.to_pairs() == [("2026-11-20", "2026-11-25")]
    later = PartitionSet.from_range(Grain.DAY, "2026-11-19", "2027-01-01")
    assert [(v, p.to_pairs()) for v, p in a.logic[DAILY].resolve(later)] == [
        (1, [("2026-11-19", "2026-11-19"), ("2026-11-26", "2027-01-01")]),
        (2, [("2026-11-20", "2026-11-25")]),
    ]


def test_new_logic_also_covers_days_the_old_logic_left_empty(analyze, known):
    whole = known[DAILY]
    gap = PartitionSet.from_range(Grain.DAY, "2026-10-04", "2026-10-04")
    known[DAILY] = whole.difference(gap)
    for mode in PlanningMode:
        assert analyze(logic_change(), known=known, mode=mode).model(DAILY).write == whole


def test_unevaluable_custom_scope_widens(analyze, known):
    scope = {"type": "CUSTOM_CONTRACT", "note": "see wiki"}
    a = analyze(logic_change(scope_override={"scope": scope, "reason": "the wiki explains it"}))
    assert a.model(DAILY).write == known[DAILY]
    assert a.confidence is Confidence.CONSERVATIVE


def test_schema_change_covers_all_history(analyze, known):
    change = ChangeRequest(
        change_type="SCHEMA_CHANGE",
        source_model=ORDERS,
        reason="type",
        changed_columns=["order_amount"],
    )
    assert analyze(change).model(MONTHLY).write == known[MONTHLY]


def test_unused_columns_do_not_excuse_a_table_that_is_rebuilt_anyway(analyze, known):
    """Rebuilding silver from bronze can change more than the column the user named."""
    fields = {"change_type": "SCHEMA_CHANGE", "reason": "type", "changed_columns": ["updated_at"]}
    a = analyze(ChangeRequest(source_model=ORDERS, **fields))
    assert a.model(DAILY).write == known[DAILY]
    unchanged = analyze(region_fix("C101", changed_columns=["updated_at"]))
    assert not unchanged.has_work, "stored rows of a source change only as described"


# --- modes, limits, errors --------------------------------------


def test_conservative_mode_is_a_superset(analyze, known):
    normal = analyze(partition_fix())
    wide = analyze(partition_fix(), mode=PlanningMode.CONSERVATIVE)
    assert wide.model(ROLLING).write == known[ROLLING]
    for m in normal.models:
        assert m.write.issubset(wide.model(m.model_id).write)


def test_exceeding_the_limit_becomes_a_full_refresh_not_a_truncation(analyze, known):
    rolling = analyze(partition_fix(), max_partitions=10).model(ROLLING)
    assert rolling.write == known[ROLLING]
    assert rolling.full_refresh
    assert not rolling.exact
    assert "nothing was truncated" in rolling.warnings[0]


def test_missing_metadata_is_an_error_not_an_empty_impact(analyze, known):
    del known[ROLLING]
    with pytest.raises(PlanningError, match="No partition metadata"):
        analyze(partition_fix(), known=known)


@pytest.mark.parametrize(
    ("change", "error"),
    [
        (lambda: partition_fix("gold.nope"), NotFoundError),
        (lambda: partition_fix(start="2026-10-10", end="2026-10-09"), InvalidPartitionError),
        (lambda: partition_fix(MONTHLY, "2026-10-10"), InvalidPartitionError),
        (lambda: region_fix(None), InvalidKeyError),
        (lambda: region_fix(101), InvalidKeyError),
        (lambda: region_fix("C101", changed_columns=["shoe_size"]), InvalidChangeError),
    ],
)
def test_requests_that_do_not_fit_the_model_are_rejected(analyze, change, error):
    with pytest.raises(error):
        analyze(change())


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"change_type": "SOURCE_PARTITION_CORRECTION"}, "requires changed_partitions"),
        ({"change_type": "BUSINESS_KEY_CORRECTION"}, "requires changed_keys"),
        ({"change_type": "BUSINESS_KEY_CORRECTION", "changed_keys": []}, "requires changed_keys"),
        (
            {"change_type": "DIMENSION_ATTRIBUTE_CORRECTION", "changed_keys": [{"a": 1}]},
            "requires changed_columns",
        ),
        ({"change_type": "TRANSFORMATION_LOGIC_CHANGE"}, "requires target_logic_version"),
        (
            {
                "change_type": "LATE_ARRIVING_DATA",
                "changed_keys": [{"a": 1}],
                "changed_partitions": [{"start": "x", "end": "x"}],
            },
            "no meaning",
        ),
    ],
)
def test_ambiguous_change_requests_are_rejected(fields, message):
    with pytest.raises(ValidationError, match=message):
        ChangeRequest(source_model=ORDERS, reason="because", **fields)


# --- synthetic graphs -------------------------------------------

SAME = {"type": "SAME_PARTITION"}


def window(n):
    return {"type": "ROLLING_WINDOW", "window_days": n}


def model(model_id, deps=(), grain="date", **extra):
    spec = {
        "model_id": model_id,
        "description": "x",
        "layer": "gold",
        "output_table": f"lakehouse.{model_id}",
        "partition_column": "p",
        "partition_type": grain,
        "primary_key": ["p"],
        "columns": [{"name": "p", "type": "date"}],
    }
    if deps:
        spec["logic_versions"] = {1: "reflow_demo.transforms.orders:run"}
        spec["dependencies"] = [
            {
                "model_id": up,
                "contract": {
                    "contract_id": f"{up}_to_{model_id}".replace(".", "_"),
                    "version": 1,
                    "effective_at": "2026-01-01",
                    "rule": rule,
                },
            }
            for up, rule in deps
        ]
    else:
        spec["kind"] = "source"
    return spec | extra


def graph(*models):
    return build_registry(
        parse_manifest({"version": 1, "models": list(models)}, "test"), ("reflow_demo.transforms.",)
    )


def spread(reg, change, **kw):
    days = PartitionSet.from_range(Grain.DAY, "2026-01-01", "2026-03-01")
    known = dict.fromkeys(reg.models, days)
    return analyze_impact(change, reg, known, FakeIndex({}), "h", **kw)


def test_diamond_paths_union_and_both_explanations_survive():
    reg = graph(
        model("t.root"),
        model("t.short", [("t.root", window(3))]),
        model("t.long", [("t.root", window(10))]),
        model("t.sink", [("t.short", SAME), ("t.long", SAME)]),
    )
    sink = spread(reg, partition_fix("t.root", "2026-01-05")).model("t.sink")
    assert sink.write.to_pairs() == [("2026-01-05", "2026-01-14")]
    assert sink.paths == (("t.root", "t.long", "t.sink"), ("t.root", "t.short", "t.sink"))
    assert {t.upstream for t in sink.traces} == {"t.short", "t.long"}


def test_windows_compose_and_the_result_is_a_fixed_point():
    reg = graph(
        model("t.root"),
        model("t.a", [("t.root", window(7))]),
        model("t.b", [("t.a", window(7)), ("t.root", SAME)]),
    )
    a = spread(reg, partition_fix("t.root", "2026-01-05"))
    assert a.model("t.b").write.to_pairs() == [("2026-01-05", "2026-01-17")]
    for m in a.models:
        for dep in reg.models[m.model_id].dependencies:
            up = a.model(dep.model_id)
            again = affected_outputs(dep.contract.rule, up.contract, m.known, m.model_id)
            assert again.partitions.issubset(m.contract)


def test_conservative_taint_reaches_later_exact_edges():
    reg = graph(
        model("t.root"),
        model("t.a", [("t.root", {"type": "UNKNOWN_OR_UNSUPPORTED"})]),
        model("t.b", [("t.a", SAME)]),
    )
    b = spread(reg, partition_fix("t.root", "2026-01-05")).model("t.b")
    assert len(b.write) == 60
    assert not b.exact


def test_global_dependency_includes_an_output_that_does_not_exist_yet():
    reg = graph(model("t.root"), model("t.share", [("t.root", {"type": "GLOBAL_DEPENDENCY"})]))
    a = spread(reg, partition_fix("t.root", "2026-03-02"))
    assert a.model("t.share").write.to_pairs() == [("2026-01-01", "2026-03-02")]


def test_hundred_models_with_many_paths_stay_bounded():
    layers = [model("t.m0")]
    for i in range(1, 100):
        layers.append(model(f"t.m{i}", [(f"t.m{j}", SAME) for j in range(max(0, i - 3), i)]))
    a = spread(graph(*layers), partition_fix("t.m0", "2026-01-05"))
    assert len(a.models) == 100
    assert a.model("t.m99").paths_truncated
    assert len(a.model("t.m99").paths) == 25


def test_registry_identity_is_recorded(analyze, registry):
    a = analyze(partition_fix(), registry=replace(registry, fingerprint="edited"))
    assert a.registry_fingerprint == "edited"


def test_dates_in_unrelated_tables_do_not_move_the_horizon(registry, known, index):
    """Another lineage may reach further. Its days do not exist for this one."""
    other = parse_manifest({"version": 1, "models": [model("stand.sales")]}, "test")
    both = build_registry([*registry.models.values(), *other], ("reflow_demo.transforms.",))
    later = PartitionSet.from_range(Grain.DAY, "2026-12-01", "2026-12-24")

    def plan(reg, tables):
        return analyze_impact(partition_fix(start="2026-11-28"), reg, tables, index, "h1")

    alone, beside = plan(registry, known), plan(both, {**known, "stand.sales": later})
    assert beside.horizon == alone.horizon == date(2026, 11, 30)
    assert writes(beside) == writes(alone)
