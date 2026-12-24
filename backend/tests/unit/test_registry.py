import copy

import pytest

from reflow.domain.errors import CycleError, ManifestError
from tests.unit.test_planner import SAME, graph, model


def test_demo_manifests_load_in_topological_order(registry):
    order = registry.dag.order
    assert len(order) == 6
    assert order.index("silver.orders") < order.index("gold.daily_customer_revenue")
    assert order.index("gold.daily_customer_revenue") < order.index("gold.customer_revenue_30d")
    assert registry.logic["gold.daily_customer_revenue"].default == 1


def test_cycles_are_named():
    with pytest.raises(CycleError, match=r"t\.a → t\.b → t\.a|t\.b → t\.a → t\.b"):
        graph(model("t.a", [("t.b", SAME)]), model("t.b", [("t.a", SAME)]))
    with pytest.raises(CycleError):
        graph(model("t.a", [("t.a", SAME)]))


def test_duplicate_missing_and_colliding_models_are_rejected():
    with pytest.raises(ManifestError, match="Duplicate model_id"):
        graph(model("t.a"), model("t.a"))
    with pytest.raises(ManifestError, match="not registered"):
        graph(model("t.a", [("t.ghost", SAME)]))
    with pytest.raises(ManifestError, match="both write"):
        graph(model("t.a"), model("t.b", output_table="lakehouse.t.a"))


@pytest.mark.parametrize(
    "entrypoint",
    [
        "os:system",
        "reflow_demo.transforms.orders:missing",
        "reflow_demo.transforms.nope:run",
        "reflow_demo.transforms.orders:run; rm -rf /",
        "rm -rf /",
    ],
)
def test_unsafe_or_missing_entrypoints_are_rejected(entrypoint):
    with pytest.raises(ManifestError, match=r"entrypoint|define"):
        graph(model("t.a"), model("t.b", [("t.a", SAME)], logic_versions={1: entrypoint}))


def test_rule_that_cannot_connect_the_grains_is_rejected():
    with pytest.raises(ManifestError, match="CALENDAR_BUCKET"):
        graph(model("t.a"), model("t.b", [("t.a", {"type": "CALENDAR_BUCKET", "bucket": "week"})]))


def join(via="t.fact", up="p", down="p"):
    return {
        "type": "KEY_FILTERED_JOIN",
        "join": {"via_model": via, "upstream_columns": [up], "via_columns": [down]},
    }


def test_key_join_requires_the_fact_to_be_a_direct_dependency():
    with pytest.raises(ManifestError, match="must also be a dependency"):
        graph(model("t.dim"), model("t.fact"), model("t.out", [("t.dim", join())]))
    graph(model("t.dim"), model("t.fact"), model("t.out", [("t.dim", join()), ("t.fact", SAME)]))


def test_key_join_columns_must_exist():
    with pytest.raises(ManifestError, match="does not exist"):
        graph(
            model("t.dim"),
            model("t.fact"),
            model("t.out", [("t.dim", join(down="ghost")), ("t.fact", SAME)]),
        )


def test_unknown_fields_are_rejected():
    with pytest.raises(ManifestError, match="windw_days"):
        graph(model("t.a", windw_days=3))


def test_enabled_model_cannot_depend_on_a_disabled_one():
    with pytest.raises(ManifestError, match="disabled"):
        graph(model("t.a", enabled=False), model("t.b", [("t.a", SAME)]))


def test_fingerprint_ignores_order_but_not_semantics():
    a, b = model("t.a"), model("t.b", [("t.a", SAME)])
    assert graph(a, b).fingerprint == graph(b, a).fingerprint
    changed = copy.deepcopy(b)
    changed["dependencies"][0]["contract"]["rule"] = {"type": "ROLLING_WINDOW", "window_days": 2}
    assert graph(a, b).fingerprint != graph(a, changed).fingerprint
