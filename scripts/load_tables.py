"""Used by scripts/add-tables.sh. Runs in the worker image, with your folder mounted at /tables.

The first time, it loads each source table from its CSV file and builds every table made from it.
After that it only loads the sources again and says which days changed, because rebuilding the
tables made from them is Reflow's job.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import yaml
from pyspark.errors import PySparkException
from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F

from reflow.domain.errors import ReflowError
from reflow.domain.impact.partitions import Grain, PartitionSet, bucket_start
from reflow.index.service import required_indexes
from reflow.registry.loader import parse_manifest
from reflow.registry.manifest import ModelKind, ModelSpec
from reflow.services.container import Services
from reflow.services.index_jobs import build_index
from reflow.settings import get_settings
from reflow.spark.context import apply_transform
from reflow.spark.session import Catalogs, create_session

FOLDER = Path("/tables")


def read_csv(spark: SparkSession, model: ModelSpec) -> DataFrame:
    file = FOLDER / f"{model.model_id.split('.')[1]}.csv"
    if not file.exists():
        raise ReflowError(f"{model.model_id} is a source, so it needs a file named {file.name}.")
    schema = ", ".join(f"{c.name} {c.type}" for c in model.columns)
    options = {"header": True, "enforceSchema": False, "mode": "FAILFAST"}
    rows = spark.read.options(**options).schema(schema).csv(str(file)).cache()
    try:
        rows.count()
    except Exception as exc:
        found = re.search(r"(?:Malformed records|CSV header)[^\n]*", str(exc))
        detail = found.group() if found else str(exc).splitlines()[0]
        raise ReflowError(f"{file.name} does not fit tables.yaml. {detail}") from exc
    return rows


def main() -> None:
    raw = yaml.safe_load((FOLDER / "tables.yaml").read_text())
    names = {m.model_id for m in parse_manifest(raw, "tables.yaml")}
    services = Services(get_settings())
    registry = services.registry()
    models = [m for m in registry.ordered() if m.model_id in names]

    spark = create_session(services.settings)
    catalog = Catalogs(spark, services.settings).branch(services.settings.production_branch)

    def table(model_id: str) -> str:
        return f"{catalog}.{registry.models[model_id].table_identifier}"

    def read(upstream: str) -> DataFrame:
        return spark.table(table(upstream))

    def create(model: ModelSpec, rows: DataFrame) -> None:
        spark.sql(f"CREATE NAMESPACE IF NOT EXISTS {table(model.model_id).rpartition('.')[0]}")
        columns = ", ".join(f"{c.name} {c.type}" for c in model.columns)
        by = f"PARTITIONED BY ({model.partition_column})" if model.partition_column else ""
        spark.sql(f"CREATE TABLE {table(model.model_id)} ({columns}) USING iceberg {by}")
        rows.writeTo(table(model.model_id)).append()
        print(f"Built {model.model_id}: {spark.table(table(model.model_id)).count()} rows")

    # Every file is read before anything is written, so a typo cannot leave half a change behind.
    files = {m.model_id: read_csv(spark, m) for m in models if m.kind is ModelKind.SOURCE}
    services.sync_registry()

    for model in models:
        exists = spark.catalog.tableExists(table(model.model_id))
        if model.kind is ModelKind.SOURCE and exists:
            old, new = spark.table(table(model.model_id)), files[model.model_id]
            changed = old.exceptAll(new).unionByName(new.exceptAll(old))
            if changed.isEmpty():
                print(f"{model.model_id}: nothing changed")
                continue
            key = model.partition_column
            days = (
                sorted(str(r[0]) for r in changed.select(key).distinct().collect()) if key else []
            )
            new.writeTo(table(model.model_id)).overwrite(F.lit(True))
            print(f"Changed {model.model_id}: {', '.join(days) or 'the whole table'}")
            print("The tables made from it are out of date now. Tell Reflow in 'New change'.")
        elif model.kind is ModelKind.SOURCE:
            create(model, files[model.model_id])
        elif not exists:
            days = [
                row[0]
                for m in (registry.models[r] for r in registry.dag.related(model.model_id))
                if m.partition_type is Grain.DAY and spark.catalog.tableExists(table(m.model_id))
                for row in spark.sql(
                    f"SELECT explode(array(min({m.partition_column}), max({m.partition_column}))) "
                    f"FROM {table(m.model_id)}"
                ).collect()
                if row[0]
            ]
            grain, horizon = model.partition_type, max(days)
            everything = (
                PartitionSet.whole_table()
                if grain is Grain.NONE
                else PartitionSet.from_range(
                    grain, bucket_start(min(days), grain), bucket_start(horizon, grain)
                )
            )
            timeline = registry.logic[model.model_id]
            create(model, apply_transform(model, timeline, everything, lambda _: read, horizon))

    for model_id, columns in required_indexes(registry):
        if model_id in names:
            build_index(services, spark, {"model_id": model_id, "columns": list(columns)})
            print(f"Built the key index of {model_id}")


if __name__ == "__main__":
    try:
        main()
    except ReflowError as exc:
        sys.exit(f"Problem: {exc.message}")
    except PySparkException as exc:
        sys.exit(f"Problem: {str(exc).splitlines()[0]}")
