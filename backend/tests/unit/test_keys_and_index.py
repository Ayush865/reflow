from dataclasses import replace

import pytest

from reflow.domain.index import IndexMeta, IndexStatus, TableVersion, index_problem
from reflow.domain.keys import NORMALIZATION_VERSION, InvalidKeyError, normalize_key


def key(*values, types):
    columns = [f"c{i}" for i in range(len(values))]
    return normalize_key(values, columns, dict(zip(columns, types, strict=True)))


def test_composite_keys_cannot_collide():
    two = ("string", "string")
    assert key("a,b", "c", types=two) != key("a", "b,c", types=two)
    assert key('a","s:b', "c", types=two) != key("a", 'b","s:c', types=two)


def test_types_are_part_of_the_key():
    assert key("1", types=["string"]) != key(1, types=["int"])
    assert key(1, types=["int"]) == key(1, types=["bigint"])


def test_strings_match_the_way_spark_matches():
    assert key("C101", types=["string"]) != key("c101", types=["string"])
    assert key("C101 ", types=["string"]) != key("C101", types=["string"])


@pytest.mark.parametrize(
    ("value", "kind"),
    [(None, "string"), (5, "string"), ("5", "int"), (True, "int"), (1.5, "double"), ("x", "date")],
)
def test_nulls_and_type_mismatches_are_rejected(value, kind):
    with pytest.raises(InvalidKeyError):
        key(value, types=[kind])


META = IndexMeta(
    "i1",
    "silver.orders",
    ("customer_id",),
    IndexStatus.COMPLETE,
    7,
    "spec-a",
    {"customer_id": "string"},
    NORMALIZATION_VERSION,
)
TABLE = TableVersion(7, "spec-a", {"customer_id": "string", "order_id": "string"})


def test_index_matching_the_table_is_usable():
    assert index_problem(META, TABLE) is None


@pytest.mark.parametrize(
    ("meta", "table", "reason"),
    [
        (None, TABLE, "no key index"),
        (replace(META, status=IndexStatus.BUILDING), TABLE, "BUILDING"),
        (replace(META, status=IndexStatus.FAILED), TABLE, "FAILED"),
        (META, replace(TABLE, snapshot_id=8), "stale"),
        (META, replace(TABLE, snapshot_id=None), "stale"),
        (META, replace(TABLE, partition_spec="spec-b"), "partition spec changed"),
        (META, replace(TABLE, column_types={"customer_id": "int"}), "type of key column"),
        (replace(META, normalization_version=0), TABLE, "normalization"),
    ],
)
def test_every_unsafe_condition_disqualifies_the_index(meta, table, reason):
    assert reason in index_problem(meta, table)
