"""Replace planned partitions on a candidate branch."""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import date
from typing import Any

from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F

from reflow.domain.errors import SparkJobError
from reflow.domain.impact.partitions import PartitionSet
from reflow.domain.logic import LogicTimeline
from reflow.domain.planning.planner import read_requirements
from reflow.registry.loader import Registry
from reflow.registry.manifest import ModelSpec
from reflow.spark.context import apply_transform
from reflow.spark.session import partition_filter


@dataclass(frozen=True)
class TaskOutcome:
    metrics: dict[str, Any]
    input_snapshots: dict[str, str | None]


def current_snapshot(spark: SparkSession, table: str) -> str | None:
    row = spark.sql(f"SELECT snapshot_id FROM {table}.refs WHERE name = 'main'").first()
    return None if row is None else str(row[0])


def recompute(
    spark: SparkSession,
    catalog: str,
    registry: Registry,
    model: ModelSpec,
    outputs: PartitionSet,
    known: dict[str, PartitionSet],
    timeline: LogicTimeline,
    horizon: date,
    tags: dict[str, str],
    drop_row: bool = False,
) -> TaskOutcome:
    """One atomic overwrite of exactly `outputs`.

    The overwrite predicate is static. Dynamic partition overwrite would leave a partition as it was
    when it recomputes to zero rows. And because Iceberg accepts rows that fall outside a static
    predicate, `apply_transform` filters to `outputs` before anything is written.
    """
    started = time.monotonic()
    sources: dict[str, DataFrame] = {}

    def read_for(scope: PartitionSet) -> Any:
        needs = {r.upstream: r.partitions for r in read_requirements(model, scope, known)}

        def read(model_id: str) -> DataFrame:
            if model_id not in needs:
                raise SparkJobError(
                    f"{model.model_id} read {model_id}, which its contracts do not declare."
                )
            upstream = registry.models[model_id]
            frame = spark.table(f"{catalog}.{upstream.table_identifier}").where(
                partition_filter(upstream, needs[model_id])
            )
            sources[f"{model_id}/{len(sources)}"] = frame
            return frame

        return read

    table = f"{catalog}.{model.table_identifier}"
    snapshots = {
        d.model_id: current_snapshot(
            spark, f"{catalog}.{registry.models[d.model_id].table_identifier}"
        )
        for d in model.dependencies
    }
    result = apply_transform(model, timeline, outputs, read_for, horizon)
    if drop_row:
        victim = result.orderBy(*model.primary_key).limit(1)
        result = result.exceptAll(victim)
    writer = result.writeTo(table)
    for key, value in tags.items():
        writer = writer.option(f"snapshot-property.reflow.{key}", value)
    writer.overwrite(F.expr(partition_filter(model, outputs)))

    row = spark.sql(
        f"SELECT snapshot_id, summary FROM {table}.snapshots ORDER BY committed_at DESC LIMIT 1"
    ).first()
    assert row is not None
    summary: dict[str, str] = row["summary"]
    if summary.get("reflow.task_id") != tags["task_id"]:
        raise SparkJobError("Another writer committed to the candidate table during this task.")
    files, size = _scanned(sources)
    return TaskOutcome(
        metrics={
            "seconds": round(time.monotonic() - started, 3),
            "rows_written": int(summary.get("added-records", 0)),
            "rows_replaced": int(summary.get("deleted-records", 0)),
            "files_written": int(summary.get("added-data-files", 0)),
            "files_replaced": int(summary.get("deleted-data-files", 0)),
            "bytes_written": int(summary.get("added-files-size", 0)),
            "bytes_replaced": int(summary.get("removed-files-size", 0)),
            "files_scanned": files,
            "bytes_scanned": size,
            "snapshot_id": str(row["snapshot_id"]),
        },
        input_snapshots=snapshots,
    )


def _scanned(sources: dict[str, DataFrame]) -> tuple[int, int]:
    """Files each scan planned to open, and their total size.

    Column pruning means fewer bytes may have been transferred, so this is an upper bound measured
    the same way the estimate is.
    """
    locations: set[str] = set()
    size = 0
    for frame in sources.values():
        for batch in _batches(frame):
            for partition in batch.planInputPartitions():
                tasks = partition.taskGroup().tasks().iterator()
                while tasks.hasNext():
                    task = tasks.next()
                    locations.add(task.file().location())
                    size += int(task.length())
    return len(locations), size


def _batches(frame: DataFrame) -> list[Any]:
    plan = frame._jdf.queryExecution().sparkPlan()
    found, pending = [], [plan]
    while pending:
        node = pending.pop()
        if node.getClass().getSimpleName() == "BatchScanExec":
            found.append(node.batch())
        children = node.children()
        pending += [children.apply(i) for i in range(children.size())]
    return found
