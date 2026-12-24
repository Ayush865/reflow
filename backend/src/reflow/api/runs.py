from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Response
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse, PlainTextResponse
from sqlalchemy import func, select

from reflow.api.deps import Actor, IdempotencyKey, Limit, Offset, ServicesDep, as_dict
from reflow.api.planning import plan_view
from reflow.api.schemas import Publish, Reject, RunCreate
from reflow.certification.certificate import render_markdown
from reflow.domain.errors import NotFoundError
from reflow.domain.runs.states import RunState
from reflow.persistence.models import (
    CertificateRow,
    ChangeRow,
    DiffRow,
    LogRow,
    MeasurementRow,
    PlanRow,
    RunRow,
    TaskRow,
    ValidationRow,
)
from reflow.services import runs as service
from reflow.services.container import Services

router = APIRouter(tags=["runs"])


def _view(services: Services, run: RunRow) -> dict[str, Any]:
    head = services.nessie.head(services.settings.production_branch)
    with services.db.session() as s:
        results = list(s.scalars(select(ValidationRow).where(ValidationRow.run_id == run.run_id)))
        counts = s.execute(
            select(TaskRow.state, func.count())
            .where(TaskRow.run_id == run.run_id)
            .group_by(TaskRow.state)
        ).all()
        measured = s.scalars(select(MeasurementRow).where(MeasurementRow.run_id == run.run_id))
        measurements = [as_dict(m) for m in measured]
        change = s.scalar(
            select(ChangeRow)
            .join(PlanRow, PlanRow.change_id == ChangeRow.change_id)
            .where(PlanRow.plan_id == run.plan_id)
        )
    unfinished = run.state not in service.TERMINAL
    gate = None
    if run.state != RunState.PUBLISHED and (results or run.state == RunState.READY_TO_PUBLISH):
        reasons = service.publish_blockers(services, run, results, acknowledged=True)
        failed_warnings = [r for r in results if not r.passed and r.severity == "WARNING"]
        if run.state != RunState.READY_TO_PUBLISH:
            reasons.insert(0, f"The run is {run.state}, not READY_TO_PUBLISH.")
        elif head != run.base_hash:
            reasons.insert(0, "Production moved after the plan was made. Create a new plan.")
        gate = {
            "open": not reasons,
            "reasons": reasons,
            "warnings_to_acknowledge": [
                *run.document["warnings"],
                *(f"{r.model_id}: {r.check_id} failed. {r.summary}" for r in failed_warnings),
            ],
        }
    return {
        **as_dict(run, "document", "idempotency_key", "run_fingerprint"),
        "change": as_dict(change, "idempotency_key") if change else None,
        "tasks": {row[0]: row[1] for row in counts},
        "totals": run.document["totals"],
        "measurements": measurements,
        "production_hash": head,
        "production_moved": unfinished and head != run.base_hash,
        "gate": gate,
    }


@router.post("/runs", status_code=202)
def start(
    body: RunCreate,
    services: ServicesDep,
    response: Response,
    idempotency_key: IdempotencyKey = None,
    actor: Actor = "local-user",
) -> dict[str, Any]:
    """Approve a plan and queue its execution on an isolated branch. This never publishes."""
    run, created = service.create_run(
        services,
        body.plan_id,
        approved_by=actor,
        idempotency_key=idempotency_key,
        fault=body.fault,
    )
    response.status_code = 202 if created else 200
    return _view(services, run)


@router.get("/runs")
def list_runs(
    services: ServicesDep, state: RunState | None = None, limit: Limit = 50, offset: Offset = 0
) -> dict[str, Any]:
    query = select(RunRow, ChangeRow).join(PlanRow, PlanRow.plan_id == RunRow.plan_id)
    query = query.join(ChangeRow, ChangeRow.change_id == PlanRow.change_id)
    if state:
        query = query.where(RunRow.state == state.value)
    with services.db.session() as s:
        total = s.scalar(select(func.count()).select_from(query.subquery()))
        rows = s.execute(query.order_by(RunRow.created_at.desc()).limit(limit).offset(offset)).all()
    return {
        "total": total,
        "items": [
            {
                **as_dict(r, "document", "idempotency_key", "run_fingerprint"),
                "change_type": c.change_type,
                "source_model": c.source_model,
                "reason": c.reason,
                "totals": r.document["totals"],
            }
            for r, c in rows
        ],
    }


@router.get("/runs/{run_id}")
def get(run_id: str, services: ServicesDep) -> dict[str, Any]:
    return _view(services, service.get_run(services, run_id))


@router.get("/runs/{run_id}/tasks")
def tasks(run_id: str, services: ServicesDep) -> list[dict[str, Any]]:
    service.get_run(services, run_id)
    with services.db.session() as s:
        rows = s.scalars(select(TaskRow).where(TaskRow.run_id == run_id).order_by(TaskRow.seq))
        return [as_dict(r) for r in rows]


@router.get("/runs/{run_id}/logs")
def logs(
    run_id: str,
    services: ServicesDep,
    after: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=1000)] = 500,
) -> list[dict[str, Any]]:
    """Pass the last seen `id` as `after` to follow along."""
    service.get_run(services, run_id)
    with services.db.session() as s:
        rows = s.scalars(
            select(LogRow)
            .where(LogRow.run_id == run_id, LogRow.id > after)
            .order_by(LogRow.id)
            .limit(limit)
        )
        return [as_dict(r) for r in rows]


@router.get("/runs/{run_id}/validations")
def validations(run_id: str, services: ServicesDep) -> list[dict[str, Any]]:
    service.get_run(services, run_id)
    with services.db.session() as s:
        rows = s.scalars(
            select(ValidationRow).where(ValidationRow.run_id == run_id).order_by(ValidationRow.id)
        )
        return [as_dict(r) for r in rows]


@router.get("/runs/{run_id}/diff")
def diff(run_id: str, services: ServicesDep, model_id: str | None = None) -> list[dict[str, Any]]:
    """Per-partition metrics in production and in the candidate."""
    service.get_run(services, run_id)
    query = select(DiffRow).where(DiffRow.run_id == run_id)
    if model_id:
        query = query.where(DiffRow.model_id == model_id)
    with services.db.session() as s:
        rows = s.scalars(query.order_by(DiffRow.model_id, DiffRow.partition))
        return [as_dict(r) for r in rows]


@router.get("/runs/{run_id}/certificate", response_model=None)
def certificate(
    run_id: str,
    services: ServicesDep,
    format: Literal["json", "markdown"] = "json",
    download: bool = False,
) -> Response | dict[str, Any]:
    service.get_run(services, run_id)
    with services.db.session() as s:
        row = s.get(CertificateRow, run_id)
    if row is None:
        raise NotFoundError("This run has no certificate yet.", run_id=run_id)
    headers = {}
    if download:
        suffix = "md" if format == "markdown" else "json"
        headers["Content-Disposition"] = f'attachment; filename="certificate-{run_id}.{suffix}"'
    if format == "markdown":
        return PlainTextResponse(
            render_markdown(row.body, row.content_hash),
            media_type="text/markdown",
            headers=headers,
        )
    return JSONResponse(jsonable_encoder(as_dict(row)), headers=headers)


@router.post("/runs/{run_id}/cancel")
def cancel(run_id: str, services: ServicesDep, actor: Actor = "local-user") -> dict[str, Any]:
    return _view(services, service.cancel_run(services, run_id, actor))


@router.post("/runs/{run_id}/retry", status_code=202)
def retry(run_id: str, services: ServicesDep, actor: Actor = "local-user") -> dict[str, Any]:
    return _view(services, service.retry_run(services, run_id, actor))


@router.post("/runs/{run_id}/reject")
def reject(
    run_id: str, body: Reject, services: ServicesDep, actor: Actor = "local-user"
) -> dict[str, Any]:
    return _view(services, service.reject_run(services, run_id, actor, body.reason))


@router.post("/runs/{run_id}/replan", status_code=201)
def replan(run_id: str, services: ServicesDep, actor: Actor = "local-user") -> dict[str, Any]:
    return plan_view(services, service.replan(services, run_id, actor))


@router.post("/runs/{run_id}/publish")
def publish(
    run_id: str, body: Publish, services: ServicesDep, actor: Actor = "local-user"
) -> dict[str, Any]:
    """Atomically move production to the certified commit, or answer 409 and change nothing."""
    run = service.publish_run(
        services, run_id, actor=actor, acknowledge_warnings=body.acknowledge_warnings
    )
    return _view(services, run)
