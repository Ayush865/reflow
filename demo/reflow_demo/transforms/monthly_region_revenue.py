from __future__ import annotations

from typing import TYPE_CHECKING

from pyspark.sql import DataFrame
from pyspark.sql import functions as F

if TYPE_CHECKING:
    from reflow.spark.context import TransformContext


def run(ctx: TransformContext) -> DataFrame:
    month = F.trunc("metric_date", "month").alias("month_start")
    return (
        ctx.read("gold.daily_customer_revenue")
        .groupBy(month, "region")
        .agg(
            F.sum("gross_revenue").alias("gross_revenue"),
            F.sum("refunded").alias("refunded"),
            F.sum("net_revenue").alias("net_revenue"),
            F.count_distinct("customer_id").alias("customers"),
        )
    )
