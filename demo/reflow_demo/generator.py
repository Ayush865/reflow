"""Deterministic synthetic orders. The same options always produce the same rows.

Every random-looking choice is a hash of (seed, row id, purpose), so output does not depend on
partitioning, core count or run order.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from pyspark.sql import Column, DataFrame, SparkSession
from pyspark.sql import functions as F

REGIONS = ("Kolkata", "Bengaluru", "Mumbai", "Delhi", "Chennai")
TIERS = ("standard", "silver", "gold")

# The guided customer orders on exactly three days, so the effect of the key index is easy to see.
GUIDED_CUSTOMER = "C101"
GUIDED_REGION = "Kolkata"
GUIDED_OFFSETS = (30, 34, 49)
# One historical day whose refunds were dropped by an old version of the orders job.
DEFECT_OFFSET = 39


@dataclass(frozen=True)
class DemoOptions:
    days: int = 91
    orders: int = 100_000
    customers: int = 5_000
    seed: int = 42
    end: date = date(2026, 11, 30)
    late_pct: float = 3.0
    duplicate_pct: float = 1.0

    def __post_init__(self) -> None:
        if self.days <= max(*GUIDED_OFFSETS, DEFECT_OFFSET):
            raise ValueError(f"days must be at least {max(*GUIDED_OFFSETS, DEFECT_OFFSET) + 1}")
        if self.orders < 1 or self.customers < 2:
            raise ValueError("at least 1 order and 2 customers are needed")

    @property
    def start(self) -> date:
        return self.end - timedelta(days=self.days - 1)

    @property
    def defect_date(self) -> date:
        return self.start + timedelta(days=DEFECT_OFFSET)

    @property
    def guided_dates(self) -> list[date]:
        return [self.start + timedelta(days=o) for o in GUIDED_OFFSETS]


def customers(spark: SparkSession, o: DemoOptions) -> DataFrame:
    pick = _picker(o.seed)
    region = F.element_at(F.lit(list(REGIONS)), pick("region", len(REGIONS)) + 1)
    tier = F.element_at(F.lit(list(TIERS)), pick("tier", len(TIERS)) + 1)
    return spark.range(o.customers).select(
        F.concat(F.lit("C"), (F.col("id") + 101).cast("string")).alias("customer_id"),
        F.when(F.col("id") == 0, F.lit(GUIDED_REGION)).otherwise(region).alias("region"),
        tier.alias("customer_tier"),
        F.lit(o.start).cast("timestamp").alias("updated_at"),
    )


def _picker(seed: int):
    def pick(purpose: str, buckets: int) -> Column:
        return F.pmod(F.xxhash64(F.lit(seed), F.col("id"), F.lit(purpose)), F.lit(buckets)).cast(
            "int"
        )

    return pick


def raw_events(spark: SparkSession, o: DemoOptions) -> DataFrame:
    """created → paid → (refunded), or created → cancelled, plus duplicates and late arrivals."""
    pick = _picker(o.seed)
    guided = len(GUIDED_OFFSETS)
    is_guided = F.col("id") < guided
    offsets = F.element_at(F.lit(list(GUIDED_OFFSETS)), (F.col("id") + 1).cast("int"))
    # Every day gets at least one ordinary order before the rest are spread by hash.
    spread = F.when(F.col("id") < guided + o.days, (F.col("id") - guided).cast("int")).otherwise(
        pick("day", o.days)
    )
    fate = pick("fate", 1000)
    orders = spark.range(o.orders + guided).select(
        "id",
        F.concat(F.lit("O"), F.lpad(F.col("id").cast("string"), 9, "0")).alias("order_id"),
        F.when(is_guided, F.lit(GUIDED_CUSTOMER))
        .otherwise(F.concat(F.lit("C"), (pick("customer", o.customers - 1) + 102).cast("string")))
        .alias("customer_id"),
        F.date_add(F.lit(o.start), F.when(is_guided, offsets).otherwise(spread)).alias(
            "order_date"
        ),
        ((pick("amount", 49_000) + 1_000) / 100).cast("decimal(12,2)").alias("amount"),
        F.when(is_guided | (F.col("id") < guided + o.days), F.lit("paid"))
        .when(fate < 80, F.lit("refunded"))
        .when(fate < 130, F.lit("cancelled"))
        .when(fate < 150, F.lit("created"))
        .otherwise(F.lit("paid"))
        .alias("fate"),
        pick("second", 80_000).alias("second"),
        pick("refund_days", 14).alias("refund_days"),
    )
    steps = (
        F.when(F.col("fate") == "created", F.array(F.lit("created")))
        .when(F.col("fate") == "cancelled", F.array(F.lit("created"), F.lit("cancelled")))
        .when(F.col("fate") == "paid", F.array(F.lit("created"), F.lit("paid")))
        .otherwise(F.array(F.lit("created"), F.lit("paid"), F.lit("refunded")))
    )
    events = orders.select("*", F.posexplode(steps).alias("step", "event_type")).select(
        "*",
        F.concat(F.col("order_id"), F.lit("-"), F.col("step").cast("string")).alias(
            "source_event_id"
        ),
    )

    def roll(purpose: str) -> Column:
        return F.pmod(F.xxhash64(F.lit(o.seed), "source_event_id", F.lit(purpose)), F.lit(10_000))

    seconds = F.col("second") + F.col("step") * 600
    delay = F.when(F.col("event_type") == "refunded", F.col("refund_days") * 86_400).otherwise(0)
    event_ts = F.timestamp_seconds(
        F.unix_timestamp(F.col("order_date").cast("timestamp")) + seconds + delay
    )
    late = F.when(roll("late") < o.late_pct * 100, roll("late_by") % 7 + 1).otherwise(0)
    events = events.withColumn("event_ts", event_ts).withColumn(
        "ingested_at", F.timestamp_seconds(F.unix_timestamp("event_ts") + 60 + late * 86_400)
    )
    duplicates = events.where(roll("duplicate") < o.duplicate_pct * 100).withColumn(
        "ingested_at", F.timestamp_seconds(F.unix_timestamp("ingested_at") + 300)
    )
    return events.unionByName(duplicates).select(
        "source_event_id",
        "order_id",
        "customer_id",
        "event_type",
        F.when(F.col("event_type").isin("paid", "refunded"), F.col("amount"))
        .otherwise(F.lit(0))
        .cast("decimal(12,2)")
        .alias("amount"),
        "event_ts",
        "ingested_at",
        "order_date",
    )


def new_orders(spark: SparkSession, day: date, count: int, tag: str) -> DataFrame:
    """Extra paid orders on an old business date, for the late-data and stale-index scenarios."""
    base = spark.range(count).select(
        F.concat(F.lit(f"L{tag}-"), F.col("id").cast("string")).alias("order_id"),
        F.concat(F.lit("C"), (F.col("id") + 102).cast("string")).alias("customer_id"),
        F.lit(day).alias("order_date"),
    )
    ts = F.col("order_date").cast("timestamp")
    return base.select(
        F.concat("order_id", F.lit("-1")).alias("source_event_id"),
        "order_id",
        "customer_id",
        F.lit("paid").alias("event_type"),
        F.lit("25.00").cast("decimal(12,2)").alias("amount"),
        ts.alias("event_ts"),
        F.current_timestamp().alias("ingested_at"),
        "order_date",
    )
