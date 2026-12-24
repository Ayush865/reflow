from __future__ import annotations

from typing import Annotated, Any

from fastapi import Depends, Header, Query, Request

from reflow.persistence.models import Base
from reflow.services.container import Services


def _services(request: Request) -> Services:
    services: Services = request.app.state.services
    return services


ServicesDep = Annotated[Services, Depends(_services)]
IdempotencyKey = Annotated[str | None, Header(max_length=200)]
Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0)]
Actor = Annotated[str, Header(alias="X-Reflow-User", max_length=200)]
"""Recorded in the audit trail. Reflow has no authentication; see docs/SECURITY.md."""

# Snapshot IDs exceed 2^53, which JavaScript cannot represent as a number.
_AS_TEXT = {"snapshot_id", "source_snapshot_id"}


def as_dict(row: Base, *exclude: str) -> dict[str, Any]:
    out = {}
    for column in row.__table__.columns:
        if column.name in exclude:
            continue
        value = getattr(row, column.name)
        out[column.name] = str(value) if column.name in _AS_TEXT and value is not None else value
    return out
