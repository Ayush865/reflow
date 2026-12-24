import pytest

from reflow.index.service import IndexWriter, latest
from reflow.persistence.models import KeyIndexRow
from reflow.services.runs import publish_run

COLUMNS = ("customer_id",)
CUSTOMER = {
    "change_type": "DIMENSION_ATTRIBUTE_CORRECTION",
    "source_model": "silver.customers",
    "changed_keys": [{"customer_id": "C101"}],
    "changed_columns": ["region"],
}


def current(stack):
    with stack.services.db.session() as s:
        return latest(s, "silver.orders", COLUMNS)


def test_index_matches_a_direct_scan_of_the_table(seeded):
    row = current(seeded)
    entries = IndexWriter(seeded.services.db).load(row.index_id)
    scanned = {
        (r["customer_id"], r["order_date"].toordinal()): r["count"]
        for r in seeded.rows("silver.orders").groupBy("customer_id", "order_date").count().collect()
    }
    indexed = {(k[4:-2], p): n for k, parts in entries.items() for p, n in parts.items()}
    assert indexed == scanned


def test_guided_customer_narrows_to_three_days(seeded):
    d = seeded.plan(**CUSTOMER).document
    daily, rolling, monthly = d["models"][1:]
    assert d["confidence"] == "EXACT_WITHIN_CONTRACT"
    assert daily["write"]["ranges"] == [[x, x] for x in ("2026-10-01", "2026-10-05", "2026-10-20")]
    assert rolling["write"]["ranges"] == [["2026-10-01", "2026-11-18"]]
    assert monthly["write"]["ranges"] == [["2026-10-01", "2026-10-01"]]


def test_stale_index_falls_back_and_a_rebuild_narrows_again(seeded):
    seeded.demo("append-orders")
    stale = seeded.plan(**CUSTOMER).document
    assert stale["confidence"] == "CONSERVATIVE"
    assert "stale" in stale["indexes"][0]["problem"]
    assert [m["write"]["count"] for m in stale["models"][1:]] == [91, 91, 3]

    seeded.job("build_index", {"model_id": "silver.orders", "columns": ["customer_id"]})
    fresh = seeded.plan(**CUSTOMER).document
    assert fresh["models"][1]["write"]["count"] == 3


def test_unrelated_commit_does_not_make_the_index_stale(seeded):
    seeded.demo("add-customer")
    assert seeded.plan(**CUSTOMER).document["confidence"] == "EXACT_WITHIN_CONTRACT"


def test_incremental_refresh_after_publish_equals_a_full_build(seeded):
    run = seeded.run(seeded.fix_orders())
    assert run.state == "READY_TO_PUBLISH", run.error
    publish_run(seeded.services, run.run_id, actor="t", acknowledge_warnings=True)
    seeded.drain()
    refreshed = current(seeded)
    assert refreshed.build_mode == "incremental"
    seeded.job("build_index", {"model_id": "silver.orders", "columns": ["customer_id"]})
    rebuilt = current(seeded)
    assert rebuilt.build_mode == "full"
    writer = IndexWriter(seeded.services.db)
    assert writer.load(refreshed.index_id) == writer.load(rebuilt.index_id)
    assert refreshed.snapshot_id == rebuilt.snapshot_id


def test_an_index_that_misses_rows_never_becomes_complete(seeded):
    services = seeded.services
    spec = services.registry().get("silver.orders")
    facts = services.facts(seeded.head, [spec])["silver.orders"]
    writer = IndexWriter(services.db)
    index_id = writer.begin(facts, COLUMNS, "full")
    with pytest.raises(RuntimeError, match="covers 1 rows"):
        writer.complete(index_id, {'["s:C101"]': {1: 1}}, 0, facts.rows)
    writer.fail(index_id, "incomplete")
    with services.db.session() as s:
        assert s.get_one(KeyIndexRow, index_id).status == "FAILED"
    # And the older, valid index is still the one in use.
    assert current(seeded).status == "COMPLETE"
