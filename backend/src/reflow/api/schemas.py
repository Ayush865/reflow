from __future__ import annotations

from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from reflow.domain.changes import ChangeRequest
from reflow.domain.planning.planner import PlanningMode


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PlanCreate(_In):
    change_id: str
    mode: PlanningMode = PlanningMode.NORMAL


class PlanPreview(_In):
    change: ChangeRequest
    mode: PlanningMode = PlanningMode.NORMAL


class RunCreate(_In):
    plan_id: str
    fault: Literal["omit_partition", "drop_row"] | None = None


class Publish(_In):
    acknowledge_warnings: bool = False


class Reject(_In):
    reason: str = Field(min_length=3, max_length=2000)


class IndexRebuild(_In):
    model_id: str
    columns: list[str] = Field(min_length=1, max_length=8)


class IndexLookupIn(_In):
    model_id: str
    columns: list[str] = Field(min_length=1, max_length=8)
    keys: list[dict[str, Any]] = Field(min_length=1, max_length=100)


class ContractsValidate(_In):
    manifest: dict[str, Any]


class DemoSeed(_In):
    reset: bool = False
    """Drops and recreates every demo table on main."""
    days: int = Field(default=91, ge=51, le=730)
    orders: int = Field(default=100_000, ge=1_000, le=5_000_000)
    customers: int = Field(default=5_000, ge=100, le=1_000_000)
    seed: int = 42
    end: date = date(2026, 11, 30)
    late_pct: float = Field(default=3.0, ge=0, le=50)
    duplicate_pct: float = Field(default=1.0, ge=0, le=50)


class DemoCorrectCustomer(_In):
    customer_id: str = Field(default="C101", max_length=100)
    region: Literal["Kolkata", "Bengaluru", "Mumbai", "Delhi", "Chennai"] | None = None
    """By default Bengaluru, or Kolkata for a customer who is already there."""


class DemoAppendOrders(_In):
    day: date | None = None
    count: int = Field(default=3, ge=1, le=1000)


class DemoBadOrder(_In):
    day: date | None = None
