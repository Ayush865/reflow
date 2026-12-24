"""The recipes. Each function makes one table from the table before it."""

from __future__ import annotations

from typing import TYPE_CHECKING

from pyspark.sql import DataFrame
from pyspark.sql import functions as F

if TYPE_CHECKING:
    from reflow.spark.context import TransformContext


def daily_total(ctx: TransformContext) -> DataFrame:
    sales = ctx.read("stand.sales")
    return sales.groupBy("day").agg(
        F.sum("cups").alias("cups"),
        F.sum(F.col("cups") * F.col("price")).alias("money"),
    )


def last_7_days(ctx: TransformContext) -> DataFrame:
    # Every day counts towards itself and the next six days.
    counts_for = F.explode(F.sequence("day", F.date_add("day", 6)))
    days = ctx.read("stand.daily_total").withColumn("counts_for", counts_for)
    return (
        days.where(F.col("counts_for") <= F.lit(ctx.horizon))
        .groupBy(F.col("counts_for").alias("day"))
        .agg(F.sum("cups").alias("cups"), F.sum("money").alias("money"))
    )


def monthly_total(ctx: TransformContext) -> DataFrame:
    month = F.trunc("day", "month").alias("month")
    days = ctx.read("stand.daily_total")
    return days.groupBy(month).agg(F.sum("cups").alias("cups"), F.sum("money").alias("money"))
