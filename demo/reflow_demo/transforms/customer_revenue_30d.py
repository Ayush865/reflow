from __future__ import annotations

from typing import TYPE_CHECKING

from pyspark.sql import DataFrame
from pyspark.sql import functions as F

if TYPE_CHECKING:
    from reflow.spark.context import TransformContext

WINDOW_DAYS = 30


def run(ctx: TransformContext) -> DataFrame:
    """Output T sums inputs [T-29, T]. Written forwards: input D contributes to D through D+29."""
    output_dates = F.sequence("metric_date", F.date_add("metric_date", WINDOW_DAYS - 1))
    return (
        ctx.read("gold.daily_customer_revenue")
        .withColumn("output_date", F.explode(output_dates))
        .where(F.col("output_date") <= F.lit(ctx.horizon))
        .groupBy(F.col("output_date").alias("metric_date"), "customer_id", "region")
        .agg(
            F.sum("gross_revenue").alias("gross_revenue"),
            F.sum("refunded").alias("refunded"),
            F.sum("net_revenue").alias("net_revenue"),
            # One input row per customer, region and day, so rows are active days.
            F.count("*").alias("active_days"),
        )
    )
