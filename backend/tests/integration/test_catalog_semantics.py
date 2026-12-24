"""Pins the Nessie and Iceberg behavior that publishing and overwriting depend on.

If an upgrade changes any of this, these tests must fail before production data does.
"""

from uuid import uuid4

import pytest
from pyspark.sql import functions as F

from reflow.domain.errors import StaleHeadError
from reflow.spark.session import Catalogs


@pytest.fixture
def lab(services, spark):
    """A private branch standing in for production, with two unrelated tables."""
    main = f"lab/{uuid4().hex[:8]}"
    services.nessie.create_branch(main, "main", services.nessie.head("main"))
    catalog = Catalogs(spark, services.settings).branch(main)
    spark.sql(f"CREATE NAMESPACE {catalog}.lab")
    for t in ("a", "b"):
        spark.sql(
            f"CREATE TABLE {catalog}.lab.{t} (id int, d date) USING iceberg PARTITIONED BY (d)"
        )
        spark.sql(
            f"INSERT INTO {catalog}.lab.{t} VALUES (1, DATE'2026-01-01'), (2, DATE'2026-01-02')"
        )
    yield main, catalog
    services.nessie.delete_branch(main, services.nessie.head(main))


@pytest.fixture
def candidate(services, spark, lab):
    main, _ = lab
    base = services.nessie.head(main)
    name = f"{main}-candidate"
    services.nessie.create_branch(name, main, base)
    catalog = Catalogs(spark, services.settings).branch(name)
    spark.sql(f"UPDATE {catalog}.lab.a SET id = 10 WHERE id = 1")
    yield name, base, services.nessie.head(name)
    services.nessie.delete_branch(name, services.nessie.head(name))


def ids(spark, table):
    return sorted(r[0] for r in spark.table(table).collect())


def test_candidate_writes_are_invisible_until_published(services, spark, lab, candidate):
    main, catalog = lab
    name, base, head = candidate
    assert ids(spark, f"{catalog}.lab.a") == [1, 2]
    assert services.nessie.changed_tables(base, head) == {"lab.a"}
    assert services.nessie.publish(main, base, name, head) == head
    assert ids(spark, f"{catalog}.lab.a") == [2, 10]


def test_publish_refuses_when_an_unrelated_table_changed(services, spark, lab, candidate):
    main, catalog = lab
    name, base, head = candidate
    spark.sql(f"INSERT INTO {catalog}.lab.b VALUES (3, DATE'2026-01-03')")
    moved = services.nessie.head(main)
    with pytest.raises(StaleHeadError):
        services.nessie.publish(main, base, name, head)
    assert services.nessie.head(main) == moved
    assert ids(spark, f"{catalog}.lab.a") == [1, 2]


def test_merge_would_have_accepted_the_same_stale_publish(services, spark, lab, candidate):
    """Why `publish` does not use merge."""
    main, catalog = lab
    name, base, head = candidate
    spark.sql(f"INSERT INTO {catalog}.lab.b VALUES (3, DATE'2026-01-03')")
    response = services.nessie._http.post(
        f"/trees/{main.replace('/', '%2F')}@{base}/history/merge",
        json={"fromRefName": name, "fromHash": head},
    )
    assert response.status_code == 200
    assert response.json()["wasApplied"]


def test_static_overwrite_clears_a_partition_that_recomputes_to_nothing(spark, lab):
    _, catalog = lab
    nothing = spark.table(f"{catalog}.lab.a").where("false")
    nothing.writeTo(f"{catalog}.lab.a").overwrite(F.expr("d = DATE'2026-01-01'"))
    assert ids(spark, f"{catalog}.lab.a") == [2]


def test_iceberg_accepts_rows_outside_the_overwrite_predicate(spark, lab):
    """Why the executor filters its output instead of relying on Iceberg to object."""
    _, catalog = lab
    stray = spark.sql("SELECT 9 AS id, DATE'2026-01-02' AS d")
    stray.writeTo(f"{catalog}.lab.a").overwrite(F.expr("d = DATE'2026-01-01'"))
    assert ids(spark, f"{catalog}.lab.a") == [2, 9]
