from __future__ import annotations

from typing import TYPE_CHECKING

from pyspark.sql import DataFrame, Window
from pyspark.sql import functions as F

if TYPE_CHECKING:
    from reflow.spark.context import TransformContext


def run(ctx: TransformContext) -> DataFrame:
    """Deduplicate deliveries of the same event, then collapse events to one row per order."""
    delivery = Window.partitionBy("order_date", "source_event_id").orderBy(F.desc("ingested_at"))
    events = (
        ctx.read("bronze.orders_raw")
        .withColumn("delivery", F.row_number().over(delivery))
        .where("delivery = 1")
    )
    latest = F.struct("event_ts", "source_event_id")

    def amount(kind: str):
        paid = F.sum(F.when(F.col("event_type") == kind, F.col("amount")))
        return F.coalesce(paid, F.lit(0)).cast("decimal(12,2)")

    last_type = F.max_by("event_type", latest)
    return events.groupBy("order_date", "order_id").agg(
        F.max_by("customer_id", latest).alias("customer_id"),
        amount("paid").alias("order_amount"),
        amount("refunded").alias("refunded_amount"),
        last_type.alias("status"),
        F.max_by("source_event_id", latest).alias("source_event_id"),
        F.max("event_ts").alias("updated_at"),
    )
