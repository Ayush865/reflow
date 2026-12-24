import json
from dataclasses import replace

import pytest

from reflow.domain.estimation.optimizer import choose_strategy
from reflow.domain.fingerprint import fingerprint
from reflow.domain.impact.partitions import PartitionSet
from reflow.domain.planning.document import PlanDocument, build_document, explain
from reflow.services.runs import _omit_partition
from tests.unit.conftest import FakeIndex
from tests.unit.test_optimizer import PROFILE, facts  # noqa: F401
from tests.unit.test_planner import (  # noqa: F401
    CUSTOMERS,
    DAILY,
    MONTHLY,
    ORDERS,
    ROLLING,
    analyze,
    partition_fix,
    region_fix,
)


@pytest.fixture
def document(registry, facts, analyze):  # noqa: F811
    def build(change, size=10_000_000, profile=PROFILE, ratios=(), **kw):
        analysis, f = analyze(change, **kw), facts(size)
        decisions = {
            m.model_id: choose_strategy(registry.models[m.model_id], m, f, profile, ratios)
            for m in analysis.models
            if m.recompute and m.write
        }
        return build_document(analysis, decisions, registry, f, profile)

    return build


def test_document_survives_json_and_keeps_its_fingerprint(document):
    d = document(region_fix("C101"))
    again = PlanDocument.model_validate(json.loads(json.dumps(d.model_dump(mode="json"))))
    assert again == d
    assert d.plan_fingerprint == fingerprint(
        again.model_dump(mode="json", exclude={"plan_fingerprint"})
    )


@pytest.mark.parametrize(
    ("ratios", "confidence"), [((), "medium"), ((1.0, 1.0), "medium"), ((1.0,) * 3, "high")]
)
def test_estimates_are_trusted_only_after_several_measured_runs(document, ratios, confidence):
    d = document(region_fix("C101"), ratios=ratios)
    assert {e.confidence for m in d.models for e in m.estimates} == {confidence}


def test_same_inputs_give_the_same_fingerprint_and_other_keys_do_not(document):
    a, b, c = (document(region_fix(k)).plan_fingerprint for k in ("C101", "C101", "C102"))
    assert a == b != c


def test_tasks_cover_exactly_what_is_rewritten(document):
    for m in document(partition_fix(), size=1000).models:
        if not m.recompute:
            continue
        rewritten = PartitionSet(m.rewrite.grain)
        for t in m.tasks:
            assert not rewritten.intersect(t.to_set())
            rewritten = rewritten.union(t.to_set())
        assert rewritten == m.rewrite.to_set()
        assert m.write.to_set().issubset(rewritten)


def test_snapshot_ids_are_text_because_javascript_rounds_them(document):
    d = document(region_fix("C101"))
    assert set(map(type, d.snapshots.values())) == {str}
    assert d.indexes[0].snapshot_id == "42"


def test_unknown_key_yields_no_impact(document):
    d = document(region_fix("C999"))
    assert d.status == "NO_IMPACT"
    assert d.totals.models == 0


# --- explain -----------------------------------------------------------------------------------


def test_explain_walks_back_to_the_changed_key(document):
    d = document(region_fix("C101", "C102"))
    e = explain(d, ROLLING, "2026-10-04")
    assert e.selected
    assert e.in_contract
    assert [(s.upstream, s.downstream) for s in e.steps] == [
        (CUSTOMERS, DAILY),
        (DAILY, ROLLING),
    ]
    # 10-04 can only have been reached by the order on 10-01, which only C101 placed.
    assert e.steps[1].from_partitions.ranges == [("2026-10-01", "2026-10-01")]
    assert e.steps[0].keys == ["customer_id=C101"]
    assert e.steps[0].index_id == "idx-1"


def test_explain_names_every_contributing_key(document):
    d = document(region_fix("C101", "C102"))
    assert explain(d, DAILY, "2026-10-05").steps[0].keys == ["customer_id=C101", "customer_id=C102"]


def test_explain_says_why_a_partition_is_not_affected(document):
    e = explain(document(region_fix("C101")), DAILY, "2026-10-02")
    assert not e.in_contract
    assert not e.steps
    assert "not affected" in e.summary


def test_explain_separates_affected_from_merely_rewritten(document):
    single = PROFILE.model_copy(update={"max_ranges_per_task": 1, "seconds_per_partition": 0})
    d = document(region_fix("C101"), size=1000, profile=single)
    e = explain(d, DAILY, "2026-10-02")
    assert (e.in_contract, e.selected) == (False, True)
    assert "RANGE" in e.summary


def test_explain_deferred_partition(document):
    e = explain(document(partition_fix(start="2026-11-20")), ROLLING, "2026-12-05")
    assert e.in_contract
    assert not e.selected
    assert "horizon" in e.summary


def test_explain_conservative_plan_never_claims_an_exact_key(document):
    d = document(region_fix("C101"), resolve_index=FakeIndex({}, problem="the key index is stale"))
    e = explain(d, DAILY, "2026-09-03")
    assert e.selected
    assert not e.steps[0].exact
    assert e.steps[0].keys == []


# --- fault injection ---------------------------------------------------------------------------


def test_omitted_partition_is_forgotten_everywhere_but_the_plan_is_untouched(document):
    d = document(region_fix("C101"))
    broken = _omit_partition(d)
    assert broken.model(DAILY).write.count == 2
    assert broken.model(DAILY).rewrite.count == 2
    assert sum(t.count for t in broken.model(DAILY).tasks) == 2
    assert d.model(DAILY).write.count == 3
    assert broken.model(MONTHLY) == d.model(MONTHLY)


def test_estimate_without_known_sizes_is_low_confidence(registry, facts, analyze):  # noqa: F811
    f = facts()
    f[DAILY] = replace(f[DAILY], stats={})
    analysis = analyze(region_fix("C101"))
    impact = next(m for m in analysis.models if m.model_id == DAILY)
    decision = choose_strategy(registry.models[DAILY], impact, f, PROFILE, [])
    document = build_document(analysis, {DAILY: decision}, registry, f, PROFILE)
    daily = next(m for m in document.models if m.model_id == DAILY)
    assert {e.confidence for e in daily.estimates} == {"low"}
