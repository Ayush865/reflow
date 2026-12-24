"""Independent reference recomputation and exact comparison.

The oracle deliberately does not look at the plan or at any key index. It recomputes, over complete
inputs, every transform that the *dependency graph* places downstream of the change, and compares
every partition of every such table. A partition the planner forgot is therefore compared too, and
shows up as different from the reference.

It shares the transform code with the executor, so it certifies selection and execution, not whether
the business logic is right. Its cost is that of a full rebuild of the affected subgraph.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from pyspark import StorageLevel
from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F

from reflow.domain.impact.partitions import Grain, PartitionSet, bucket_start
from reflow.domain.logic import LogicTimeline
from reflow.registry.loader import Registry
from reflow.registry.manifest import ModelKind, ModelSpec
from reflow.spark.context import apply_transform
from reflow.spark.session import partition_label

_END = date(9999, 1, 1)
MAX_EXAMPLES = 10


@dataclass(frozen=True)
class PartitionDifference:
    partition: str
    missing_rows: int
    """In the reference but not in the candidate."""
    unexpected_rows: int
    """In the candidate but not in the reference."""


@dataclass(frozen=True)
class Comparison:
    model_id: str
    candidate_rows: int
    reference_rows: int
    partitions_compared: int
    differences: dict[str, PartitionDifference] = field(default_factory=dict)
    candidate_digest: str = ""
    reference_digest: str = ""


def _all_time(grain: Grain) -> PartitionSet:
    if grain is Grain.NONE:
        return PartitionSet.whole_table()
    return PartitionSet.from_range(
        grain, bucket_start(date(1, 1, 8), grain), bucket_start(_END, grain)
    )


class Oracle:
    def __init__(
        self,
        spark: SparkSession,
        registry: Registry,
        base_catalog: str,
        timelines: Mapping[str, LogicTimeline],
    ) -> None:
        self._spark = spark
        self._registry = registry
        self._base = base_catalog
        self._timelines = timelines
        self._frames: dict[str, DataFrame] = {}

    def scope(self, source_model: str) -> list[ModelSpec]:
        """Transforms to rebuild: the source itself if it is one, and all its descendants."""
        wanted = {source_model, *self._registry.dag.descendants(source_model)}
        return [
            m
            for m in self._registry.ordered()
            if m.model_id in wanted and m.kind is ModelKind.TRANSFORM and m.enabled
        ]

    def _input(self, model_id: str) -> DataFrame:
        if model_id in self._frames:
            return self._frames[model_id]
        table = self._registry.models[model_id].table_identifier
        return self._spark.table(f"{self._base}.{table}")

    def _horizon(self, source_model: str, changed_until: date | None) -> date:
        """Taken from the data itself, not from the plan."""
        days = [changed_until] if changed_until else []
        for model_id in sorted(self._registry.dag.related(source_model)):
            model = self._registry.models[model_id]
            if model.partition_type is Grain.DAY and model.enabled:
                column = model.partition_column
                row = self._spark.sql(
                    f"SELECT max({column}) FROM {self._base}.{model.table_identifier}"
                ).first()
                if row and row[0]:
                    days.append(row[0])
        return max(days)

    def build(self, source_model: str, changed_until: date | None) -> dict[str, DataFrame]:
        horizon = self._horizon(source_model, changed_until)
        built = {}
        for model in self.scope(source_model):
            frame = apply_transform(
                model,
                self._timelines[model.model_id],
                _all_time(model.partition_type),
                lambda _scope: self._input,
                horizon,
            ).persist(StorageLevel.MEMORY_AND_DISK)
            self._frames[model.model_id] = built[model.model_id] = frame
        return built

    def close(self) -> None:
        for frame in self._frames.values():
            frame.unpersist()
        self._frames.clear()


def _digest(frame: DataFrame, columns: list[str]) -> tuple[int, str]:
    """Row count and an order-independent digest that is sensitive to duplicates."""
    row = (
        frame.select(F.xxhash64(*columns).cast("decimal(38,0)").alias("h"))
        .agg(F.count("*"), F.coalesce(F.sum("h"), F.lit(0).cast("decimal(38,0)")))
        .first()
    )
    assert row is not None
    return int(row[0]), f"xxhash64-sum:{int(row[1])}"


def uneven_rows(left: DataFrame, right: DataFrame, columns: list[str]) -> DataFrame:
    """Rows that do not occur equally often on both sides, with `_n` = left count - right count.

    Grouping treats nulls as equal and keeps duplicate counts.
    """
    signed = left.select(*columns, F.lit(1).alias("_sign")).unionByName(
        right.select(*columns, F.lit(-1).alias("_sign"))
    )
    return signed.groupBy(*columns).agg(F.sum("_sign").alias("_n")).where("_n <> 0")


def compare(
    model: ModelSpec, candidate: DataFrame, reference: DataFrame, compared_partitions: int
) -> Comparison:
    """Exact multiset comparison."""
    columns = [c.name for c in model.columns]
    uneven = uneven_rows(candidate, reference, columns)
    partition: Any = F.col(model.partition_column) if model.partition_column else F.lit(None)
    rows = (
        uneven.groupBy(partition.alias("p"))
        .agg(
            F.sum(F.when(F.col("_n") < 0, -F.col("_n")).otherwise(0)).alias("missing"),
            F.sum(F.when(F.col("_n") > 0, F.col("_n")).otherwise(0)).alias("unexpected"),
        )
        .orderBy("p")
        .collect()
    )
    candidate_rows, candidate_digest = _digest(candidate, columns)
    reference_rows, reference_digest = _digest(reference, columns)
    return Comparison(
        model_id=model.model_id,
        candidate_rows=candidate_rows,
        reference_rows=reference_rows,
        partitions_compared=compared_partitions,
        differences={
            partition_label(r["p"]): PartitionDifference(
                partition_label(r["p"]), int(r["missing"]), int(r["unexpected"])
            )
            for r in rows
        },
        candidate_digest=candidate_digest,
        reference_digest=reference_digest,
    )
