"""Demo data operations. These stand in for upstream systems, which is why they write to main."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, timedelta
from typing import Any

from pyspark.sql import DataFrame, SparkSession
from pyspark.sql import functions as F
from sqlalchemy import select, update

from reflow.domain.errors import ConflictError, ReflowError
from reflow.domain.impact.partitions import Grain, PartitionSet, bucket_start
from reflow.domain.logic import LogicTimeline
from reflow.domain.runs.states import ACTIVE
from reflow.index.service import required_indexes
from reflow.persistence.db import audit
from reflow.persistence.models import ModelRow, RunRow
from reflow.registry.loader import Registry
from reflow.registry.manifest import ModelKind, ModelSpec
from reflow.services.container import Services
from reflow.services.index_jobs import build_index
from reflow.spark.context import apply_transform
from reflow.spark.session import Catalogs
from reflow_demo.generator import (
    GUIDED_CUSTOMER,
    GUIDED_REGION,
    REGIONS,
    DemoOptions,
    customers,
    new_orders,
    raw_events,
)


class DemoJobs:
    def __init__(self, services: Services, spark: SparkSession) -> None:
        if not services.settings.demo_mode:
            raise ReflowError("Demo operations are disabled. Set REFLOW_DEMO_MODE=true.")
        self._services = services
        self._spark = spark
        self._catalog = Catalogs(spark, services.settings).branch(
            services.settings.production_branch
        )

    def run(self, operation: str, options: dict[str, Any]) -> dict[str, Any]:
        operations: dict[str, Callable[..., dict[str, Any]]] = {
            "seed": self.seed,
            "correct-customer": self.correct_customer,
            "append-orders": self.append_orders,
            "add-customer": self.add_customer,
            "inject-bad-order": self.inject_bad_order,
            "remove-bad-order": self.remove_bad_order,
        }
        if operation not in operations:
            raise ReflowError(f"Unknown demo operation '{operation}'.")
        result = operations[operation](**options)
        head = self._services.nessie.head(self._services.settings.production_branch)
        with self._services.db.session() as s:
            audit(s, f"demo.{operation}", main=head, result=result)
        return {**result, "main": head}

    def _table(self, model_id: str) -> str:
        return f"{self._catalog}.{self._services.registry().get(model_id).table_identifier}"

    # --- seed --------------------------------------------------------------------------------

    def seed(self, reset: bool = False, **raw: Any) -> dict[str, Any]:
        if "end" in raw:
            raw["end"] = date.fromisoformat(raw["end"])
        o = DemoOptions(**raw)
        registry = self._services.registry()
        head = self._services.nessie.head(self._services.settings.production_branch)
        models = self._demo_models(registry)
        facts = self._services.metadata.facts(head, models)
        existing = [m for m, f in facts.items() if f.version.snapshot_id is not None]
        if existing and not reset:
            raise ConflictError(
                "The lakehouse already has data. Reset it to start over; that drops every demo "
                "table on main.",
                tables=existing,
            )
        with self._services.db.session() as s:
            active = s.scalars(
                select(RunRow.run_id).where(RunRow.state.in_([a.value for a in ACTIVE]))
            ).all()
            if active:
                raise ConflictError(f"Finish or reject these runs first: {', '.join(active)}.")
            ids = [m.model_id for m in models]
            s.execute(
                update(ModelRow).where(ModelRow.model_id.in_(ids)).values(logic_timeline=None)
            )
        registry = self._services.sync_registry()
        for namespace in sorted({m.table_identifier.split(".")[0] for m in models}):
            self._spark.sql(f"CREATE NAMESPACE IF NOT EXISTS {self._catalog}.{namespace}")
        self._create(registry, "silver.customers", customers(self._spark, o))
        self._create(registry, "bronze.orders_raw", raw_events(self._spark, o))
        for model in models:
            if model.kind is ModelKind.TRANSFORM:
                self._create(registry, model.model_id, self._build(registry, model, o))
        indexes = [
            build_index(self._services, self._spark, {"model_id": m, "columns": list(c)})
            for m, c in required_indexes(registry)
            if registry.models[m] in models
        ]
        return {
            "start": str(o.start),
            "end": str(o.end),
            "defect_date": str(o.defect_date),
            "customer_id": GUIDED_CUSTOMER,
            "customer_dates": [str(d) for d in o.guided_dates],
            "rows": {
                m.model_id: self._spark.table(f"{self._catalog}.{m.table_identifier}").count()
                for m in models
            },
            "indexes": [i["index_id"] for i in indexes],
        }

    @staticmethod
    def _demo_models(registry: Registry) -> list[ModelSpec]:
        """Everything made from the generated sources only. Tables that users added are theirs."""
        mine = {"bronze.orders_raw", "silver.customers"}
        for model in registry.ordered():
            if model.dependencies and all(d.model_id in mine for d in model.dependencies):
                mine.add(model.model_id)
        return [m for m in registry.ordered() if m.model_id in mine]

    def _create(self, registry: Registry, model_id: str, frame: DataFrame) -> None:
        model = registry.models[model_id]
        table = f"{self._catalog}.{model.table_identifier}"
        self._spark.sql(f"DROP TABLE IF EXISTS {table}")
        columns = ", ".join(f"{c.name} {c.type}" for c in model.columns)
        partitioning = (
            f"PARTITIONED BY ({model.partition_column})"
            if model.partition_type is not Grain.NONE
            else ""
        )
        self._spark.sql(
            f"CREATE TABLE {table} ({columns}) USING iceberg {partitioning} "
            "TBLPROPERTIES ('format-version'='2')"
        )
        frame.select(*(c.name for c in model.columns)).writeTo(table).append()

    def _build(self, registry: Registry, model: ModelSpec, o: DemoOptions) -> DataFrame:
        def read(upstream: str) -> DataFrame:
            table = registry.models[upstream].table_identifier
            return self._spark.table(f"{self._catalog}.{table}")

        grain = model.partition_type
        everything = _between(grain, o.start, o.end)
        timeline = LogicTimeline(model.initial_logic_version)
        frame = apply_transform(model, timeline, everything, lambda _: read, o.end)
        if model.model_id == "silver.orders":
            # The seeded defect: on one day an old job version ignored refunds.
            frame = frame.withColumn(
                "refunded_amount",
                F.when(F.col("order_date") == F.lit(o.defect_date), F.lit(0))
                .otherwise(F.col("refunded_amount"))
                .cast("decimal(12,2)"),
            )
        return frame

    # --- changes made by upstream systems ----------------------------------------------------

    def correct_customer(
        self, customer_id: str = GUIDED_CUSTOMER, region: str | None = None
    ) -> dict[str, Any]:
        if region is not None and region not in REGIONS:
            raise ReflowError(f"Choose a region from {list(REGIONS)}.")
        table = self._spark.table(self._table("silver.customers"))
        row = table.where(F.col("customer_id") == F.lit(customer_id)).first()
        if row is None:
            raise ReflowError(f"Customer '{customer_id}' does not exist.")
        region = region or (GUIDED_REGION if row["region"] == "Bengaluru" else "Bengaluru")
        if row["region"] == region:
            raise ConflictError(f"{customer_id} is already in {region}.")
        self._spark.sql(
            f"UPDATE {self._table('silver.customers')} "
            "SET region = :region, updated_at = current_timestamp() WHERE customer_id = :id",
            args={"region": region, "id": customer_id},
        )
        return {
            "customer_id": customer_id,
            "before": row["region"],
            "after": region,
            "change_request": {
                "change_type": "DIMENSION_ATTRIBUTE_CORRECTION",
                "source_model": "silver.customers",
                "reason": f"Customer {customer_id} was recorded in {row['region']} but is in "
                f"{region}.",
                "changed_keys": [{"customer_id": customer_id}],
                "changed_columns": ["region"],
            },
        }

    def append_orders(self, day: str | None = None, count: int = 3) -> dict[str, Any]:
        """Late orders reach bronze and silver, but the key index is not told."""
        if not 1 <= count <= 1000:
            raise ReflowError("count must be between 1 and 1000.")
        silver = self._table("silver.orders")
        bounds = self._spark.sql(f"SELECT min(order_date), max(order_date) FROM {silver}").first()
        if bounds is None or bounds[1] is None:
            raise ConflictError("Seed the demo first.")
        target = date.fromisoformat(day) if day else bounds[1] - timedelta(days=10)
        if not bounds[0] <= target <= bounds[1]:
            raise ReflowError(f"day must be between {bounds[0]} and {bounds[1]}.")
        tag = self._services.nessie.head(self._services.settings.production_branch)[:8]
        events = new_orders(self._spark, target, count, tag).persist()
        try:
            events.writeTo(self._table("bronze.orders_raw")).append()
            registry = self._services.registry()
            model = registry.models["silver.orders"]
            rows = apply_transform(
                model,
                registry.logic["silver.orders"],
                _between(Grain.DAY, target, target),
                lambda _: lambda _model: events,
                target,
            )
            rows.writeTo(silver).append()
        finally:
            events.unpersist()
        return {
            "day": str(target),
            "orders": count,
            "change_request": {
                "change_type": "LATE_ARRIVING_DATA",
                "source_model": "silver.orders",
                "reason": f"{count} orders for {target} arrived late.",
                "changed_partitions": [{"start": str(target), "end": str(target)}],
            },
        }

    def add_customer(self) -> dict[str, Any]:
        """An unrelated commit to production, for the stale-publish demonstration."""
        customer = "N" + self._services.nessie.head(self._services.settings.production_branch)[:8]
        self._spark.sql(
            f"INSERT INTO {self._table('silver.customers')} "
            "VALUES (:id, 'Delhi', 'standard', current_timestamp())",
            args={"id": customer},
        )
        return {"customer_id": customer}

    def inject_bad_order(self, day: str | None = None) -> dict[str, Any]:
        """A source event with no customer. The transform is right; the data is not."""
        bronze = self._table("bronze.orders_raw")
        last = self._spark.sql(f"SELECT max(order_date) FROM {bronze}").first()
        if last is None or last[0] is None:
            raise ConflictError("Seed the demo first.")
        target = date.fromisoformat(day) if day else last[0]
        event = new_orders(self._spark, target, 1, "BAD").withColumn(
            "customer_id", F.lit(None).cast("string")
        )
        event.writeTo(bronze).append()
        return {
            "day": str(target),
            "change_request": {
                "change_type": "SOURCE_PARTITION_CORRECTION",
                "source_model": "bronze.orders_raw",
                "reason": f"The source system redelivered {target}.",
                "changed_partitions": [{"start": str(target), "end": str(target)}],
            },
        }

    def remove_bad_order(self) -> dict[str, Any]:
        self._spark.sql(
            f"DELETE FROM {self._table('bronze.orders_raw')} WHERE order_id LIKE 'LBAD-%'"
        )
        return {}


def _between(grain: Grain, start: date, end: date) -> PartitionSet:
    return PartitionSet.from_range(grain, bucket_start(start, grain), bucket_start(end, grain))
