from __future__ import annotations

from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Response
from sqlalchemy import func, select, text

from reflow.api.deps import Limit, Offset, ServicesDep, as_dict
from reflow.domain.errors import NotFoundError
from reflow.domain.keys import NORMALIZATION_VERSION
from reflow.persistence.models import AuditRow, JobRow, SnapshotRow, WorkerRow, now
from reflow.services.container import Services

router = APIRouter(tags=["health"])
api = APIRouter(tags=["system"])


@router.get("/health/live")
def live() -> dict[str, str]:
    return {"status": "ok"}


def _checks(services: Services) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    try:
        with services.db.session() as s:
            version = s.scalar(text("SELECT version_num FROM alembic_version"))
            seen = s.scalar(select(func.max(WorkerRow.seen_at)))
        out["database"] = {"ok": True, "detail": f"schema {version}"}
        alive = seen is not None and seen > now() - timedelta(
            seconds=services.settings.heartbeat_seconds * 4
        )
        out["worker"] = {
            "ok": alive,
            "detail": f"last seen {seen:%Y-%m-%d %H:%M:%S} UTC" if seen else "never seen",
        }
    except Exception as exc:
        out["database"] = {"ok": False, "detail": type(exc).__name__}
        out["worker"] = {"ok": False, "detail": "unknown"}
    try:
        head = services.nessie.head(services.settings.production_branch)
        out["catalog"] = {"ok": True, "detail": f"main at {head[:12]}"}
    except Exception as exc:
        out["catalog"] = {"ok": False, "detail": str(exc)[:200]}
    return out


@router.get("/health/ready")
def ready(services: ServicesDep, response: Response) -> dict[str, Any]:
    """Ready to serve requests. A missing worker is reported but does not fail readiness."""
    checks = _checks(services)
    ok = checks["database"]["ok"] and checks["catalog"]["ok"]
    response.status_code = 200 if ok else 503
    return {"status": "ok" if ok else "unavailable", "checks": checks}


@api.get("/system/info")
def info(services: ServicesDep) -> dict[str, Any]:
    checks = _checks(services)
    settings = services.settings
    with services.db.session() as s:
        queued = s.scalar(select(func.count()).where(JobRow.state == "QUEUED"))
        workers = [as_dict(w) for w in s.scalars(select(WorkerRow).order_by(WorkerRow.seen_at))]
    recent = now() - timedelta(minutes=5)
    return {
        "version": "0.1.0",
        "production_branch": settings.production_branch,
        "production_hash": services.nessie.head(settings.production_branch)
        if checks["catalog"]["ok"]
        else None,
        "demo_mode": settings.demo_mode,
        "warnings_block_publish": settings.warnings_block_publish,
        "candidate_retention_days": settings.candidate_retention_days,
        "key_normalization_version": NORMALIZATION_VERSION,
        "resource_profile": services.profile.model_dump(mode="json"),
        "queued_jobs": queued,
        "workers": [w for w in workers if w["seen_at"] > recent],
        "checks": checks,
        "services": {
            "nessie": settings.nessie_url,
            "object_store": settings.s3_endpoint,
            "bucket": settings.s3_bucket,
        },
    }


@api.get("/jobs/{job_id}")
def job(job_id: str, services: ServicesDep) -> dict[str, Any]:
    with services.db.session() as s:
        row = s.get(JobRow, job_id)
    if row is None:
        raise NotFoundError(f"Job '{job_id}' does not exist.")
    return as_dict(row, "payload")


@api.get("/audit")
def audit_events(
    services: ServicesDep,
    run_id: str | None = None,
    plan_id: str | None = None,
    change_id: str | None = None,
    event: str | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> dict[str, Any]:
    query = select(AuditRow)
    for column, value in (
        (AuditRow.run_id, run_id),
        (AuditRow.plan_id, plan_id),
        (AuditRow.change_id, change_id),
        (AuditRow.event, event),
    ):
        if value is not None:
            query = query.where(column == value)
    with services.db.session() as s:
        total = s.scalar(select(func.count()).select_from(query.subquery()))
        rows = s.scalars(query.order_by(AuditRow.id.desc()).limit(limit).offset(offset)).all()
    return {"total": total, "items": [as_dict(r) for r in rows]}


@api.get("/snapshots")
def snapshots(
    services: ServicesDep, model_id: str | None = None, limit: Limit = 50
) -> list[dict[str, Any]]:
    """Table states Reflow has planned against, newest first."""
    query = select(SnapshotRow).order_by(SnapshotRow.id.desc()).limit(limit)
    if model_id:
        query = query.where(SnapshotRow.model_id == model_id)
    with services.db.session() as s:
        return [as_dict(r) for r in s.scalars(query)]
