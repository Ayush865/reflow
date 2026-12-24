"""Relational schema. JSONB holds only naturally variable documents; everything queried is typed."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any
from uuid import uuid4

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from reflow.domain.runs.states import ACTIVE

Json = dict[str, Any]


def now() -> datetime:
    return datetime.now(UTC)


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex[:16]}"


class Base(DeclarativeBase):
    type_annotation_map = {  # noqa: RUF012
        Json: JSONB,
        datetime: DateTime(timezone=True),
        str: Text,
        list[int]: ARRAY(Integer),
        list[str]: ARRAY(Text),
    }


class ModelRow(Base):
    __tablename__ = "model_registry"

    model_id: Mapped[str] = mapped_column(primary_key=True)
    enabled: Mapped[bool]
    layer: Mapped[str]
    spec: Mapped[Json]
    logic_timeline: Mapped[Json | None]
    """Which logic version defines each partition of production. Advances only on publish."""
    registry_fingerprint: Mapped[str]
    updated_at: Mapped[datetime] = mapped_column(default=now, onupdate=now)


class ContractRow(Base):
    __tablename__ = "impact_contracts"

    contract_id: Mapped[str] = mapped_column(primary_key=True)
    upstream: Mapped[str] = mapped_column(index=True)
    downstream: Mapped[str] = mapped_column(index=True)
    current_version: Mapped[int]
    active: Mapped[bool] = mapped_column(default=True)


class ContractVersionRow(Base):
    __tablename__ = "impact_contract_versions"

    contract_id: Mapped[str] = mapped_column(
        ForeignKey("impact_contracts.contract_id"), primary_key=True
    )
    version: Mapped[int] = mapped_column(primary_key=True)
    content_hash: Mapped[str]
    body: Mapped[Json]
    effective_at: Mapped[date]
    registered_at: Mapped[datetime] = mapped_column(default=now)


class ChangeRow(Base):
    __tablename__ = "change_requests"

    change_id: Mapped[str] = mapped_column(primary_key=True)
    change_type: Mapped[str] = mapped_column(index=True)
    source_model: Mapped[str] = mapped_column(index=True)
    reason: Mapped[str]
    source_snapshot_id: Mapped[int | None] = mapped_column(BigInteger)
    requested_by: Mapped[str]
    request: Mapped[Json]
    idempotency_key: Mapped[str | None] = mapped_column(unique=True)
    created_at: Mapped[datetime] = mapped_column(default=now, index=True)


class SnapshotRow(Base):
    __tablename__ = "table_snapshot_registry"
    __table_args__ = (UniqueConstraint("catalog_hash", "model_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    catalog_hash: Mapped[str]
    model_id: Mapped[str] = mapped_column(index=True)
    snapshot_id: Mapped[int | None] = mapped_column(BigInteger)
    partition_spec: Mapped[str]
    partitions: Mapped[int]
    files: Mapped[int]
    bytes: Mapped[int] = mapped_column(BigInteger)
    rows: Mapped[int] = mapped_column(BigInteger)
    observed_at: Mapped[datetime] = mapped_column(default=now)


class KeyIndexRow(Base):
    __tablename__ = "key_partition_indexes"
    __table_args__ = (
        CheckConstraint("status IN ('BUILDING','COMPLETE','FAILED')", name="status_known"),
        Index("ix_key_index_lookup", "model_id", "columns", "created_at"),
    )

    index_id: Mapped[str] = mapped_column(primary_key=True)
    model_id: Mapped[str]
    columns: Mapped[list[str]]
    status: Mapped[str]
    snapshot_id: Mapped[int | None] = mapped_column(BigInteger)
    partition_spec: Mapped[str]
    column_types: Mapped[Json]
    normalization_version: Mapped[int]
    build_mode: Mapped[str]
    """`full`, or `incremental` when only rewritten partitions were scanned."""
    key_count: Mapped[int | None]
    entry_count: Mapped[int | None]
    indexed_rows: Mapped[int | None] = mapped_column(BigInteger)
    null_key_rows: Mapped[int | None] = mapped_column(BigInteger)
    error: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(default=now)
    completed_at: Mapped[datetime | None]


class KeyIndexEntryRow(Base):
    """One row per key. The partitions a key occurs in are parallel arrays, not one row each."""

    __tablename__ = "key_partition_index_entries"

    index_id: Mapped[str] = mapped_column(
        ForeignKey("key_partition_indexes.index_id", ondelete="CASCADE"), primary_key=True
    )
    normalized_key: Mapped[str] = mapped_column(primary_key=True)
    partitions: Mapped[list[int]]
    row_counts: Mapped[list[int]]


class PlanRow(Base):
    """Immutable. A new catalog state means a new plan that points back via `supersedes`."""

    __tablename__ = "impact_plans"

    plan_id: Mapped[str] = mapped_column(primary_key=True)
    change_id: Mapped[str] = mapped_column(ForeignKey("change_requests.change_id"), index=True)
    status: Mapped[str]
    confidence: Mapped[str]
    mode: Mapped[str]
    base_hash: Mapped[str]
    registry_fingerprint: Mapped[str]
    plan_fingerprint: Mapped[str] = mapped_column(index=True)
    document: Mapped[Json]
    supersedes: Mapped[str | None] = mapped_column(ForeignKey("impact_plans.plan_id"))
    idempotency_key: Mapped[str | None] = mapped_column(unique=True)
    created_at: Mapped[datetime] = mapped_column(default=now, index=True)


class PlanPartitionRow(Base):
    __tablename__ = "impact_partitions"
    __table_args__ = (Index("ix_impact_partitions_plan", "plan_id", "model_id", "role"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    plan_id: Mapped[str] = mapped_column(ForeignKey("impact_plans.plan_id", ondelete="CASCADE"))
    model_id: Mapped[str]
    role: Mapped[str]
    """contract, write, rewrite, deferred, or read"""
    read_from: Mapped[str | None]
    grain: Mapped[str]
    range_start: Mapped[date] = mapped_column(Date)
    range_end: Mapped[date] = mapped_column(Date)


class PlanPathRow(Base):
    __tablename__ = "impact_paths"

    id: Mapped[int] = mapped_column(primary_key=True)
    plan_id: Mapped[str] = mapped_column(
        ForeignKey("impact_plans.plan_id", ondelete="CASCADE"), index=True
    )
    model_id: Mapped[str]
    path: Mapped[list[str]]
    contracts: Mapped[list[str]]


class StrategyRow(Base):
    __tablename__ = "strategy_estimates"
    __table_args__ = (UniqueConstraint("plan_id", "model_id", "strategy"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    plan_id: Mapped[str] = mapped_column(ForeignKey("impact_plans.plan_id", ondelete="CASCADE"))
    model_id: Mapped[str] = mapped_column(index=True)
    strategy: Mapped[str]
    valid: Mapped[bool]
    selected: Mapped[bool]
    partitions: Mapped[int]
    bytes_read: Mapped[int | None] = mapped_column(BigInteger)
    bytes_written: Mapped[int | None] = mapped_column(BigInteger)
    seconds: Mapped[float | None] = mapped_column(Float)
    unscaled_seconds: Mapped[float | None] = mapped_column(Float)


class MeasurementRow(Base):
    """What one model of one run actually cost, next to what the plan predicted."""

    __tablename__ = "run_measurements"

    run_id: Mapped[str] = mapped_column(ForeignKey("execution_runs.run_id"), primary_key=True)
    model_id: Mapped[str] = mapped_column(primary_key=True)
    strategy: Mapped[str]
    estimated_seconds: Mapped[float | None] = mapped_column(Float)
    unscaled_seconds: Mapped[float | None] = mapped_column(Float)
    actual_seconds: Mapped[float] = mapped_column(Float)
    estimated_bytes_read: Mapped[int | None] = mapped_column(BigInteger)
    actual_bytes_read: Mapped[int | None] = mapped_column(BigInteger)
    estimated_bytes_written: Mapped[int | None] = mapped_column(BigInteger)
    actual_bytes_written: Mapped[int | None] = mapped_column(BigInteger)
    rows_written: Mapped[int | None] = mapped_column(BigInteger)
    recorded_at: Mapped[datetime] = mapped_column(default=now, index=True)


_ACTIVE_SQL = ", ".join(f"'{s.value}'" for s in sorted(ACTIVE))


class RunRow(Base):
    __tablename__ = "execution_runs"
    __table_args__ = (
        # The same plan can have one live run. The database enforces it, not a check in Python.
        Index(
            "uq_one_active_run",
            "run_fingerprint",
            unique=True,
            postgresql_where=text(f"state IN ({_ACTIVE_SQL})"),
        ),
        Index("ix_runs_state_created", "state", "created_at"),
    )

    run_id: Mapped[str] = mapped_column(primary_key=True)
    plan_id: Mapped[str] = mapped_column(ForeignKey("impact_plans.plan_id"), index=True)
    state: Mapped[str]
    run_fingerprint: Mapped[str]
    idempotency_key: Mapped[str | None] = mapped_column(unique=True)
    branch: Mapped[str] = mapped_column(unique=True)
    base_hash: Mapped[str]
    candidate_hash: Mapped[str | None]
    published_hash: Mapped[str | None]
    approved_by: Mapped[str]
    fault: Mapped[str | None]
    """Deliberate defect for demonstrating certification. Never set outside demo mode."""
    document: Mapped[Json]
    """The plan as executed. Differs from the plan's own document only when a fault was injected."""
    cancel_requested: Mapped[bool] = mapped_column(default=False)
    error: Mapped[Json | None]
    created_at: Mapped[datetime] = mapped_column(default=now, index=True)
    updated_at: Mapped[datetime] = mapped_column(default=now, onupdate=now)
    finished_at: Mapped[datetime | None]
    published_at: Mapped[datetime | None]


class TaskRow(Base):
    __tablename__ = "execution_tasks"
    __table_args__ = (UniqueConstraint("run_id", "seq"),)

    task_id: Mapped[str] = mapped_column(primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("execution_runs.run_id", ondelete="CASCADE"))
    seq: Mapped[int]
    model_id: Mapped[str]
    partitions: Mapped[Json]
    state: Mapped[str] = mapped_column(String(16), default="PENDING")
    """PENDING, RUNNING, SUCCEEDED, FAILED"""
    attempt: Mapped[int] = mapped_column(default=0)
    commit_hash: Mapped[str | None]
    input_snapshots: Mapped[Json | None]
    metrics: Mapped[Json | None]
    error: Mapped[str | None]
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]


class LogRow(Base):
    __tablename__ = "run_logs"
    __table_args__ = (Index("ix_run_logs_run", "run_id", "id"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("execution_runs.run_id", ondelete="CASCADE"))
    task_id: Mapped[str | None]
    level: Mapped[str] = mapped_column(String(8))
    message: Mapped[str]
    fields: Mapped[Json]
    at: Mapped[datetime] = mapped_column(default=now)


class ValidationRow(Base):
    __tablename__ = "validation_results"
    __table_args__ = (Index("ix_validation_run", "run_id", "id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("execution_runs.run_id", ondelete="CASCADE"))
    model_id: Mapped[str]
    check_id: Mapped[str]
    category: Mapped[str]
    """certification or quality"""
    severity: Mapped[str]
    passed: Mapped[bool]
    summary: Mapped[str]
    measured: Mapped[Json]
    expected: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(default=now)


class DiffRow(Base):
    __tablename__ = "run_diffs"

    run_id: Mapped[str] = mapped_column(
        ForeignKey("execution_runs.run_id", ondelete="CASCADE"), primary_key=True
    )
    model_id: Mapped[str] = mapped_column(primary_key=True)
    partition: Mapped[str] = mapped_column(primary_key=True)
    before: Mapped[Json | None]
    after: Mapped[Json | None]
    rows_changed: Mapped[Json | None]
    """Rows removed and added against production, with an example of each."""


class CertificateRow(Base):
    __tablename__ = "correctness_certificates"

    run_id: Mapped[str] = mapped_column(ForeignKey("execution_runs.run_id"), primary_key=True)
    schema_version: Mapped[int]
    body: Mapped[Json]
    content_hash: Mapped[str]
    issued_at: Mapped[datetime] = mapped_column(default=now, onupdate=now)


class JobRow(Base):
    __tablename__ = "jobs"
    __table_args__ = (Index("ix_jobs_claim", "state", "available_at"),)

    job_id: Mapped[str] = mapped_column(primary_key=True)
    kind: Mapped[str]
    payload: Mapped[Json]
    state: Mapped[str] = mapped_column(String(16), default="QUEUED")
    """QUEUED, RUNNING, SUCCEEDED, FAILED"""
    attempts: Mapped[int] = mapped_column(default=0)
    lease_owner: Mapped[str | None]
    lease_epoch: Mapped[int] = mapped_column(default=0)
    """Raised on every claim. A worker holding an older epoch has lost the job."""
    lease_expires_at: Mapped[datetime | None]
    available_at: Mapped[datetime] = mapped_column(default=now)
    result: Mapped[Json | None]
    error: Mapped[Json | None]
    created_at: Mapped[datetime] = mapped_column(default=now, index=True)
    finished_at: Mapped[datetime | None]


class WorkerRow(Base):
    __tablename__ = "worker_heartbeats"

    worker_id: Mapped[str] = mapped_column(primary_key=True)
    started_at: Mapped[datetime]
    seen_at: Mapped[datetime]
    current_job: Mapped[str | None]


class AuditRow(Base):
    """Append-only. A trigger created in the first migration rejects UPDATE and DELETE."""

    __tablename__ = "audit_events"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    at: Mapped[datetime] = mapped_column(default=now, index=True)
    actor: Mapped[str]
    event: Mapped[str] = mapped_column(index=True)
    change_id: Mapped[str | None] = mapped_column(index=True)
    plan_id: Mapped[str | None] = mapped_column(index=True)
    run_id: Mapped[str | None] = mapped_column(index=True)
    data: Mapped[Json]
