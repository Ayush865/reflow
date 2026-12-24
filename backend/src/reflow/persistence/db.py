from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session, sessionmaker

from reflow.persistence.models import AuditRow


def make_engine(url: str) -> Engine:
    return create_engine(url, pool_pre_ping=True, pool_size=5, max_overflow=10)


class Database:
    def __init__(self, url: str) -> None:
        self.engine = make_engine(url)
        self._sessions = sessionmaker(self.engine, expire_on_commit=False)

    @contextmanager
    def session(self) -> Iterator[Session]:
        """One transaction: commits on success, rolls back on any exception."""
        with self._sessions.begin() as session:
            yield session


def audit(
    session: Session,
    event: str,
    *,
    actor: str = "system",
    change_id: str | None = None,
    plan_id: str | None = None,
    run_id: str | None = None,
    **data: Any,
) -> None:
    session.add(
        AuditRow(
            event=event, actor=actor, change_id=change_id, plan_id=plan_id, run_id=run_id, data=data
        )
    )
