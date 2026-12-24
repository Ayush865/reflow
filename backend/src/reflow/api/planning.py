from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Response
from sqlalchemy import func, select

from reflow.api.deps import Actor, IdempotencyKey, Limit, Offset, ServicesDep, as_dict
from reflow.api.schemas import PlanCreate, PlanPreview
from reflow.domain.changes import ChangeRequest
from reflow.domain.errors import NotFoundError
from reflow.domain.planning.document import Explanation, PlanDocument, explain
from reflow.persistence.models import ChangeRow, PlanRow, RunRow
from reflow.services.container import Services
from reflow.services.planning import compute_plan, create_change, create_plan, get_plan

router = APIRouter(tags=["planning"])


@router.post("/changes", status_code=201)
def submit_change(
    change: ChangeRequest,
    services: ServicesDep,
    response: Response,
    idempotency_key: IdempotencyKey = None,
) -> dict[str, Any]:
    row, created = create_change(services, change, idempotency_key)
    response.status_code = 201 if created else 200
    return as_dict(row, "idempotency_key")


@router.get("/changes")
def list_changes(services: ServicesDep, limit: Limit = 50, offset: Offset = 0) -> dict[str, Any]:
    with services.db.session() as s:
        total = s.scalar(select(func.count(ChangeRow.change_id)))
        rows = s.scalars(
            select(ChangeRow).order_by(ChangeRow.created_at.desc()).limit(limit).offset(offset)
        ).all()
    return {"total": total, "items": [as_dict(r, "idempotency_key") for r in rows]}


@router.get("/changes/{change_id}")
def get_change(change_id: str, services: ServicesDep) -> dict[str, Any]:
    with services.db.session() as s:
        row = s.get(ChangeRow, change_id)
        if row is None:
            raise NotFoundError(f"Change request '{change_id}' does not exist.")
        plans = s.scalars(
            select(PlanRow.plan_id)
            .where(PlanRow.change_id == change_id)
            .order_by(PlanRow.created_at.desc())
        ).all()
    return {**as_dict(row, "idempotency_key"), "plan_ids": list(plans)}


@router.post("/plans/preview")
def preview(body: PlanPreview, services: ServicesDep) -> PlanDocument:
    """Compute a plan without storing anything."""
    body.change.check_against(services.registry().get(body.change.source_model))
    return compute_plan(services, body.change, body.mode)


@router.post("/plans", status_code=201)
def submit_plan(
    body: PlanCreate,
    services: ServicesDep,
    response: Response,
    idempotency_key: IdempotencyKey = None,
    actor: Actor = "local-user",
) -> dict[str, Any]:
    row, created = create_plan(services, body.change_id, body.mode, idempotency_key, actor=actor)
    response.status_code = 201 if created else 200
    return plan_view(services, row)


def plan_view(services: Services, row: PlanRow) -> dict[str, Any]:
    """Adds what is true now, which a stored immutable plan cannot know about itself."""
    head = services.nessie.head(services.settings.production_branch)
    with services.db.session() as s:
        runs = s.execute(
            select(RunRow.run_id, RunRow.state)
            .where(RunRow.plan_id == row.plan_id)
            .order_by(RunRow.created_at.desc())
        ).all()
    problems = []
    if head != row.base_hash:
        problems.append("Production has changed since this plan was made.")
    if services.registry().fingerprint != row.registry_fingerprint:
        problems.append("Models, contracts or transform code changed since this plan was made.")
    return {
        **as_dict(row, "idempotency_key"),
        "current_production_hash": head,
        "stale": bool(problems),
        "stale_reasons": problems,
        "runs": [{"run_id": r.run_id, "state": r.state} for r in runs],
    }


@router.get("/plans")
def list_plans(services: ServicesDep, limit: Limit = 50, offset: Offset = 0) -> dict[str, Any]:
    with services.db.session() as s:
        total = s.scalar(select(func.count(PlanRow.plan_id)))
        rows = s.execute(
            select(PlanRow, ChangeRow)
            .join(ChangeRow, ChangeRow.change_id == PlanRow.change_id)
            .order_by(PlanRow.created_at.desc())
            .limit(limit)
            .offset(offset)
        ).all()
    return {
        "total": total,
        "items": [
            {
                **as_dict(p, "document", "idempotency_key"),
                "change_type": c.change_type,
                "source_model": c.source_model,
                "reason": c.reason,
                "totals": p.document["totals"],
            }
            for p, c in rows
        ],
    }


@router.get("/plans/{plan_id}")
def plan(plan_id: str, services: ServicesDep) -> dict[str, Any]:
    return plan_view(services, get_plan(services, plan_id))


@router.get("/plans/{plan_id}/explain")
def explain_partition(
    plan_id: str, model_id: str, partition: str, services: ServicesDep
) -> Explanation:
    document = PlanDocument.model_validate(get_plan(services, plan_id).document)
    services.registry().get(model_id)
    return explain(document, model_id, partition)


@router.get("/plans/{plan_id}/strategies")
def strategies(plan_id: str, services: ServicesDep) -> list[dict[str, Any]]:
    document = PlanDocument.model_validate(get_plan(services, plan_id).document)
    return [
        {
            "model_id": m.model_id,
            "selected": m.strategy,
            "rationale": m.rationale,
            "estimates": [e.model_dump(mode="json") for e in m.estimates],
        }
        for m in document.models
        if m.recompute
    ]
