from __future__ import annotations

from decimal import Decimal
from typing import TYPE_CHECKING

from pyspark.sql import DataFrame
from pyspark.sql import functions as F

if TYPE_CHECKING:
    from reflow.spark.context import TransformContext

PROCESSING_FEE_RATE = Decimal("0.02")


def _revenue(ctx: TransformContext, fee_rate: Decimal) -> DataFrame:
    orders = ctx.read("silver.orders").where(F.col("status").isin("paid", "refunded"))
    customers = ctx.read("silver.customers").select("customer_id", "region")
    fee = F.round(F.col("order_amount") * F.lit(fee_rate), 2).cast("decimal(12,2)")
    totals = (
        orders.join(customers, "customer_id", "left")
        .withColumn("region", F.coalesce("region", F.lit("UNKNOWN")))
        .groupBy(F.col("order_date").alias("metric_date"), "customer_id", "region")
        .agg(
            F.sum("order_amount").alias("gross_revenue"),
            F.sum("refunded_amount").alias("refunded"),
            F.sum(fee).alias("processing_fee"),
            F.count("*").alias("paid_orders"),
        )
    )
    net = F.col("gross_revenue") - F.col("refunded") - F.col("processing_fee")
    return totals.withColumn("net_revenue", net)


def run(ctx: TransformContext) -> DataFrame:
    """Logic version 1: net revenue is gross minus refunds."""
    return _revenue(ctx, Decimal("0"))


def run_with_processing_fee(ctx: TransformContext) -> DataFrame:
    """Logic version 2: net revenue also subtracts the 2% payment processing fee."""
    return _revenue(ctx, PROCESSING_FEE_RATE)
