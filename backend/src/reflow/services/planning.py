"""Change requests and plans. Read-only with respect to the lakehouse."""

from __future__ import annotations

from itertools import pairwise

from sqlalchemy import select
from sqlalchemy.orm import Session

from reflow.domain.changes import ChangeRequest
from reflow.domain.errors import ConflictError, NotFoundError, PlanningError
from reflow.domain.estimation.optimizer import choose_strategy
from reflow.domain.impact.partitions import parse_partition
from reflow.domain.planning.document import Partitions, PlanDocument, build_document
from reflow.domain.planning.planner import PlanningMode, analyze_impact
from reflow.index.service import make_resolver
from reflow.persistence.db import audit
from reflow.persistence.models import (
    ChangeRow,
    MeasurementRow,
    PlanPartitionRow,
    PlanPathRow,
    PlanRow,
    RunRow,
    StrategyRow,
    new_id,
)
from reflow.services.container import Services
from reflow.services.production import require_no_interrupted_publish

HISTORY = 5


def create_change(
    services: Services, change: ChangeRequest, idempotency_key: str | None = None
) -> tuple[ChangeRow, bool]:
    """Returns the row and whether it was created now."""
    registry = services.registry()
    change.check_against(registry.get(change.source_model))
    body = change.model_dump(mode="json")
    with services.db.session() as s:
        if idempotency_key:
            existing = s.scalar(
                select(ChangeRow).where(ChangeRow.idempotency_key == idempotency_key)
            )
            if existing:
                if existing.request != body:
                    raise ConflictError("This Idempotency-Key was used for a different change.")
                return existing, False
        row = ChangeRow(
            change_id=new_id("chg"),
            change_type=change.change_type.value,
            source_model=change.source_model,
            reason=change.reason,
            source_snapshot_id=change.source_snapshot_id,
            requested_by=change.requested_by,
            request=body,
            idempotency_key=idempotency_key,
        )
        s.add(row)
        s.flush()
        audit(
            s,
            "change.created",
            actor=change.requested_by,
            change_id=row.change_id,
            change_type=row.change_type,
            source_model=row.source_model,
        )
        return row, True


def compute_plan(services: Services, change: ChangeRequest, mode: PlanningMode) -> PlanDocument:
    """Everything a plan needs, computed at one catalog hash. Writes nothing to the lakehouse."""
    registry = services.registry()
    base_hash = services.nessie.head(services.settings.production_branch)
    require_no_interrupted_publish(services, base_hash)
    facts = services.facts(base_hash, [m for m in registry.models.values() if m.enabled])
    if change.source_snapshot_id is not None:
        current = facts[change.source_model].version.snapshot_id
        if current != change.source_snapshot_id:
            raise ConflictError(
                f"The change describes snapshot {change.source_snapshot_id} of "
                f"{change.source_model}, which is now at {current}. Check it still applies.",
                current_snapshot_id=str(current),
            )
    analysis = analyze_impact(
        change,
        registry,
        {m: f.partitions for m, f in facts.items()},
        make_resolver(services.db, facts),
        base_hash,
        mode,
        services.settings.max_partitions_per_model,
    )
    decisions = {}
    with services.db.session() as s:
        for impact in analysis.models:
            if impact.recompute and impact.write:
                spec = registry.models[impact.model_id]
                ratios = _observed_ratios(s, impact.model_id)
                decisions[impact.model_id] = choose_strategy(
                    spec, impact, facts, services.profile, ratios
                )
    return build_document(analysis, decisions, registry, facts, services.profile)


def _observed_ratios(session: Session, model_id: str) -> list[float]:
    rows = session.scalars(
        select(MeasurementRow)
        .join(RunRow, RunRow.run_id == MeasurementRow.run_id)
        .where(
            MeasurementRow.model_id == model_id,
            MeasurementRow.unscaled_seconds > 0,
            RunRow.fault.is_(None),
        )
        .order_by(MeasurementRow.recorded_at.desc())
        .limit(HISTORY)
    )
    return [r.actual_seconds / r.unscaled_seconds for r in rows if r.unscaled_seconds]


def create_plan(
    services: Services,
    change_id: str,
    mode: PlanningMode = PlanningMode.NORMAL,
    idempotency_key: str | None = None,
    supersedes: str | None = None,
    actor: str = "local-user",
) -> tuple[PlanRow, bool]:
    with services.db.session() as s:
        if idempotency_key:
            existing = s.scalar(select(PlanRow).where(PlanRow.idempotency_key == idempotency_key))
            if existing:
                if (existing.change_id, existing.mode) != (change_id, mode.value):
                    raise ConflictError("This Idempotency-Key was used for a different plan.")
                return existing, False
        change_row = s.get(ChangeRow, change_id)
        if change_row is None:
            raise NotFoundError(f"Change request '{change_id}' does not exist.")
        change = ChangeRequest.model_validate(change_row.request)

    document = compute_plan(services, change, mode)
    with services.db.session() as s:
        row = PlanRow(
            plan_id=new_id("plan"),
            change_id=change_id,
            status=document.status,
            confidence=document.confidence.value,
            mode=mode.value,
            base_hash=document.base_hash,
            registry_fingerprint=document.registry_fingerprint,
            plan_fingerprint=document.plan_fingerprint,
            document=document.model_dump(mode="json"),
            supersedes=supersedes,
            idempotency_key=idempotency_key,
        )
        s.add(row)
        s.flush()
        _store_details(s, row.plan_id, document)
        audit(
            s,
            "plan.created",
            actor=actor,
            change_id=change_id,
            plan_id=row.plan_id,
            fingerprint=row.plan_fingerprint,
            confidence=row.confidence,
            base_hash=row.base_hash,
            supersedes=supersedes,
        )
        override = document.change.scope_override
        if override:
            audit(
                s,
                "plan.scope_overridden",
                actor=actor,
                change_id=change_id,
                plan_id=row.plan_id,
                scope=override.scope.model_dump(mode="json"),
                reason=override.reason,
            )
        return row, True


def _store_details(s: Session, plan_id: str, document: PlanDocument) -> None:
    for m in document.models:
        roles: list[tuple[str, str | None, Partitions]] = [
            ("contract", None, m.contract),
            ("write", None, m.write),
            ("rewrite", None, m.rewrite),
            ("deferred", None, m.deferred),
            *(("read", r.upstream, r.partitions) for r in m.reads),
        ]
        for role, read_from, parts in roles:
            for start, end in parts.ranges:
                s.add(
                    PlanPartitionRow(
                        plan_id=plan_id,
                        model_id=m.model_id,
                        role=role,
                        read_from=read_from,
                        grain=parts.grain.value,
                        range_start=parse_partition(start, parts.grain),
                        range_end=parse_partition(end, parts.grain),
                    )
                )
        contract_of = {(t.upstream, t.downstream): t.contract_id for t in _all_traces(document)}
        for path in m.paths:
            hops = pairwise(path)
            s.add(
                PlanPathRow(
                    plan_id=plan_id,
                    model_id=m.model_id,
                    path=path,
                    contracts=[contract_of.get(h, "unknown") for h in hops],
                )
            )
        for e in m.estimates:
            s.add(
                StrategyRow(
                    plan_id=plan_id,
                    model_id=m.model_id,
                    strategy=e.strategy.value,
                    valid=e.valid,
                    selected=e.strategy is m.strategy,
                    partitions=e.write.count,
                    bytes_read=e.read.bytes if e.read else None,
                    bytes_written=e.written.bytes if e.written else None,
                    seconds=e.seconds,
                    unscaled_seconds=e.unscaled_seconds,
                )
            )


def _all_traces(document: PlanDocument) -> list:  # type: ignore[type-arg]
    return [t for m in document.models for t in m.traces]


def get_plan(services: Services, plan_id: str) -> PlanRow:
    with services.db.session() as s:
        row = s.get(PlanRow, plan_id)
    if row is None:
        raise NotFoundError(f"Plan '{plan_id}' does not exist.")
    return row


def runnable_document(row: PlanRow) -> PlanDocument:
    document = PlanDocument.model_validate(row.document)
    if document.status != "READY":
        raise PlanningError("This plan found nothing to recompute, so there is nothing to run.")
    return document
