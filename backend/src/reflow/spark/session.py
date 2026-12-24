"""Spark session and catalogs. A catalog is bound to one Nessie reference for its whole life."""

from __future__ import annotations

import re
from typing import Any

from pyspark.sql import SparkSession

from reflow.domain.impact.partitions import WHOLE_TABLE, PartitionSet, from_ordinal
from reflow.registry.manifest import ModelSpec
from reflow.settings import Settings


def create_session(settings: Settings) -> SparkSession:
    extensions = "org.apache.iceberg.spark.extensions.IcebergSparkSessionExtensions"
    session = (
        SparkSession.builder.master(settings.spark_master)
        .appName("reflow-worker")
        .config("spark.driver.memory", settings.spark_driver_memory)
        .config("spark.sql.extensions", extensions)
        .config("spark.sql.session.timeZone", "UTC")
        .config("spark.sql.ansi.enabled", "true")
        .config("spark.sql.shuffle.partitions", "8")
        .config("spark.sql.adaptive.enabled", "true")
        .config("spark.ui.enabled", "false")
        .getOrCreate()
    )
    session.sparkContext.setLogLevel("ERROR")
    return session


class Catalogs:
    """`branch(...)` is writable; `pinned(...)` reads one immutable commit."""

    def __init__(self, spark: SparkSession, settings: Settings) -> None:
        self._spark = spark
        self._settings = settings

    def _register(self, name: str, ref: str) -> str:
        prefix = f"spark.sql.catalog.{name}"
        if self._spark.conf.get(prefix, None) is None:
            uri = f"{self._settings.nessie_url}/iceberg/{ref.replace('/', '%2F')}"
            self._spark.conf.set(f"{prefix}.type", "rest")
            self._spark.conf.set(f"{prefix}.uri", uri)
            self._spark.conf.set(f"{prefix}.cache-enabled", "false")
            self._spark.conf.set(prefix, "org.apache.iceberg.spark.SparkCatalog")
        return name

    def branch(self, branch: str) -> str:
        return self._register("b_" + re.sub(r"\W", "_", branch), branch)

    def pinned(self, catalog_hash: str, branch: str | None = None) -> str:
        ref = f"{branch or self._settings.production_branch}@{catalog_hash}"
        return self._register(f"h_{catalog_hash[:24]}", ref)


def partition_filter(model: ModelSpec, partitions: PartitionSet) -> str:
    """SQL predicate selecting exactly `partitions`. Built from parsed dates, never from input."""
    if model.partition_column is None:
        return "true"
    if not partitions:
        return "false"
    grain = partitions.grain
    return " OR ".join(
        f"({model.partition_column} BETWEEN DATE'{from_ordinal(a, grain)}' "
        f"AND DATE'{from_ordinal(b, grain)}')"
        for a, b in partitions.ranges
    )


def partition_label(value: Any) -> str:
    return "*" if value is None or value == WHOLE_TABLE else str(value)
