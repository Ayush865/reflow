from __future__ import annotations

import importlib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

from pyspark.sql import DataFrame

from reflow.domain.impact.partitions import PartitionSet
from reflow.domain.logic import LogicTimeline
from reflow.registry.manifest import ModelSpec
from reflow.spark.session import partition_filter


@dataclass(frozen=True)
class TransformContext:
    """All a transform may see. It cannot tell a selective run from the oracle."""

    read: Callable[[str], DataFrame]
    horizon: date


def apply_transform(
    model: ModelSpec,
    timeline: LogicTimeline,
    outputs: PartitionSet,
    read_for: Callable[[PartitionSet], Callable[[str], DataFrame]],
    horizon: date,
) -> DataFrame:
    """Build exactly `outputs`, using for each partition the logic version that defines it."""
    parts: list[DataFrame] = []
    for version, scope in timeline.resolve(outputs):
        # The registry only accepts allow-listed modules, so this cannot import arbitrary code.
        module, _, function = model.logic_versions[version].partition(":")
        transform = getattr(importlib.import_module(module), function)
        frame: DataFrame = transform(TransformContext(read_for(scope), horizon))
        parts.append(frame.where(partition_filter(model, scope)))
    result = parts[0]
    for part in parts[1:]:
        result = result.unionByName(part)
    return result.selectExpr(*(f"CAST({c.name} AS {c.type}) AS {c.name}" for c in model.columns))
