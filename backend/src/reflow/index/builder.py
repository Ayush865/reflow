"""Build key-to-partition indexes by scanning the real table with Spark."""

from __future__ import annotations

from pyspark.sql import SparkSession

from reflow.domain.estimation.facts import TableFacts
from reflow.domain.impact.partitions import PartitionSet, to_ordinal
from reflow.domain.index import IndexStatus, index_problem
from reflow.domain.keys import has_null, normalize_key
from reflow.index.service import Entries, IndexWriter, to_meta
from reflow.persistence.models import KeyIndexRow
from reflow.registry.manifest import ModelSpec
from reflow.spark.session import partition_filter


def _scan(
    spark: SparkSession,
    table: str,
    model: ModelSpec,
    columns: tuple[str, ...],
    types: dict[str, str],
    where: str = "true",
) -> tuple[Entries, int]:
    """Spark groups the raw values; one Python function normalizes them, here and for lookups."""
    rows = (
        spark.table(table)
        .where(where)
        .groupBy(*columns, model.partition_column or "")
        .count()
        .toLocalIterator()
    )
    entries: Entries = {}
    nulls = 0
    for row in rows:
        values, partition, count = list(row[: len(columns)]), row[len(columns)], int(row["count"])
        if has_null(values):
            nulls += count
            continue
        key = normalize_key(values, columns, types)
        parts, ordinal = entries.setdefault(key, {}), to_ordinal(partition, model.partition_type)
        # Added, not assigned: two spellings of one Unicode string normalize to the same key.
        parts[ordinal] = parts.get(ordinal, 0) + count
    return entries, nulls


def build_full(
    spark: SparkSession,
    writer: IndexWriter,
    catalog: str,
    model: ModelSpec,
    columns: tuple[str, ...],
    facts: TableFacts,
) -> str:
    index_id = writer.begin(facts, columns, "full")
    try:
        entries, nulls = _scan(
            spark,
            f"{catalog}.{model.table_identifier}",
            model,
            columns,
            dict(facts.version.column_types),
        )
        writer.complete(index_id, entries, nulls, facts.rows)
    except Exception as exc:
        writer.fail(index_id, str(exc))
        raise
    return index_id


def refresh(
    spark: SparkSession,
    writer: IndexWriter,
    catalog: str,
    model: ModelSpec,
    columns: tuple[str, ...],
    old_index: KeyIndexRow | None,
    old_facts: TableFacts,
    new_facts: TableFacts,
    rewritten: PartitionSet,
) -> str:
    """Carry an index across a publish by rescanning only the partitions that were rewritten.

    Sound only if the old index was valid for the table as it was before the publish and nothing
    else changed since; certification has proven the latter. Otherwise a full build runs instead.
    The final row count must match the table, so a wrong assumption fails instead of passing.
    """
    reusable = (
        old_index is not None
        and old_index.status == IndexStatus.COMPLETE.value
        and old_index.null_key_rows == 0
        and index_problem(to_meta(old_index), old_facts.version) is None
        and old_facts.version.partition_spec == new_facts.version.partition_spec
    )
    if not reusable or old_index is None:
        return build_full(spark, writer, catalog, model, columns, new_facts)
    index_id = writer.begin(new_facts, columns, "incremental")
    try:
        gone = {to_ordinal(p, model.partition_type) for p in rewritten}
        kept = {
            key: left
            for key, parts in writer.load(old_index.index_id).items()
            if (left := {p: n for p, n in parts.items() if p not in gone})
        }
        fresh, nulls = _scan(
            spark,
            f"{catalog}.{model.table_identifier}",
            model,
            columns,
            dict(new_facts.version.column_types),
            partition_filter(model, rewritten),
        )
        for key, parts in fresh.items():
            kept.setdefault(key, {}).update(parts)
        writer.complete(index_id, kept, nulls, new_facts.rows)
    except Exception as exc:
        writer.fail(index_id, str(exc))
        raise
    return index_id
