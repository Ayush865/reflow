"""The comparison itself: it must notice what naive comparisons miss."""

import pytest

from reflow.certification.oracle import compare
from reflow.registry.manifest import ColumnSpec


@pytest.fixture
def check(spark, registry_model):
    def run(candidate, reference):
        def frame(data):
            f = spark.createDataFrame(data, "k string, v int, d string")
            return f.selectExpr("k", "v", "CAST(d AS date) AS d")

        return compare(registry_model, frame(candidate), frame(reference), 1)

    return run


@pytest.fixture
def registry_model(services):
    model = services.registry().get("gold.daily_customer_revenue")
    columns = [
        ColumnSpec(name=n, type=t) for n, t in (("k", "string"), ("v", "int"), ("d", "date"))
    ]
    return model.model_copy(update={"columns": columns, "partition_column": "d"})


D = "2026-01-01"


def test_equal_in_any_order(check):
    c = check([("a", 1, D), ("b", None, D)], [("b", None, D), ("a", 1, D)])
    assert not c.differences
    assert c.candidate_digest == c.reference_digest


@pytest.mark.parametrize(
    ("candidate", "reference", "missing", "unexpected"),
    [
        ([("a", 1, D)], [("a", 1, D), ("b", 2, D)], 1, 0),
        ([("a", 1, D), ("b", 2, D)], [("a", 1, D)], 0, 1),
        ([("a", 2, D)], [("a", 1, D)], 1, 1),
        ([("a", None, D)], [("a", 0, D)], 1, 1),
        # A set-based comparison would call these equal.
        ([("a", 1, D)], [("a", 1, D), ("a", 1, D)], 1, 0),
        ([("a", 1, D)] * 3, [("a", 1, D)], 0, 2),
    ],
    ids=["missing", "extra", "changed", "null-vs-zero", "duplicate-lost", "duplicate-added"],
)
def test_differences_are_counted(check, candidate, reference, missing, unexpected):
    c = check(candidate, reference)
    assert (c.differences[D].missing_rows, c.differences[D].unexpected_rows) == (
        missing,
        unexpected,
    )
    assert c.candidate_digest != c.reference_digest


def test_a_partition_that_exists_on_one_side_only(check):
    c = check([("a", 1, D)], [("a", 1, D), ("a", 1, "2026-01-02")])
    assert list(c.differences) == ["2026-01-02"]
