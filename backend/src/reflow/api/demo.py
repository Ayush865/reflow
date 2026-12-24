"""Buttons for the guided demo. Each one queues real work for the worker."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter

from reflow.api.deps import Actor, ServicesDep
from reflow.api.schemas import DemoAppendOrders, DemoBadOrder, DemoCorrectCustomer, DemoSeed
from reflow.domain.errors import NotFoundError
from reflow.execution.queue import enqueue
from reflow.persistence.db import audit
from reflow.services.container import Services

router = APIRouter(prefix="/demo", tags=["demo"])


def _start(
    services: Services, operation: str, options: dict[str, Any], actor: str
) -> dict[str, str]:
    if not services.settings.demo_mode:
        raise NotFoundError("Demo operations are disabled.")
    with services.db.session() as s:
        job_id = enqueue(s, "demo", {"operation": operation, "options": options})
        audit(s, "demo.requested", actor=actor, job_id=job_id, operation=operation, options=options)
    return {"job_id": job_id}


@router.post("/seed", status_code=202)
def seed(body: DemoSeed, services: ServicesDep, actor: Actor = "local-user") -> dict[str, str]:
    return _start(services, "seed", body.model_dump(mode="json"), actor)


@router.post("/correct-customer", status_code=202)
def correct_customer(
    body: DemoCorrectCustomer, services: ServicesDep, actor: Actor = "local-user"
) -> dict[str, str]:
    return _start(services, "correct-customer", body.model_dump(mode="json"), actor)


@router.post("/append-orders", status_code=202)
def append_orders(
    body: DemoAppendOrders, services: ServicesDep, actor: Actor = "local-user"
) -> dict[str, str]:
    return _start(services, "append-orders", body.model_dump(mode="json"), actor)


@router.post("/add-customer", status_code=202)
def add_customer(services: ServicesDep, actor: Actor = "local-user") -> dict[str, str]:
    return _start(services, "add-customer", {}, actor)


@router.post("/inject-bad-order", status_code=202)
def inject_bad_order(
    body: DemoBadOrder, services: ServicesDep, actor: Actor = "local-user"
) -> dict[str, str]:
    return _start(services, "inject-bad-order", body.model_dump(mode="json"), actor)


@router.post("/remove-bad-order", status_code=202)
def remove_bad_order(services: ServicesDep, actor: Actor = "local-user") -> dict[str, str]:
    return _start(services, "remove-bad-order", {}, actor)
