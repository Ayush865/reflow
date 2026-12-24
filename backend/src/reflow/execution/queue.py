"""Durable job queue on Postgres: SKIP LOCKED claims, expiring leases, fencing epochs."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import and_, or_, select, update
from sqlalchemy.orm import Session

from reflow.domain.errors import LeaseLostError
from reflow.persistence.db import Database
from reflow.persistence.models import JobRow, new_id, now


@dataclass(frozen=True)
class Lease:
    job_id: str
    kind: str
    payload: dict[str, Any]
    owner: str
    epoch: int
    attempts: int


def enqueue(session: Session, kind: str, payload: dict[str, Any]) -> str:
    job = JobRow(job_id=new_id("job"), kind=kind, payload=payload)
    session.add(job)
    session.flush()
    return job.job_id


class JobQueue:
    def __init__(self, db: Database, lease_seconds: float, max_attempts: int) -> None:
        self._db = db
        self._lease = timedelta(seconds=lease_seconds)
        self._max_attempts = max_attempts

    def claim(self, owner: str) -> Lease | None:
        """Take the oldest available job, including one whose worker stopped renewing its lease."""
        moment = now()
        with self._db.session() as s:
            job = s.scalar(
                select(JobRow)
                .where(
                    or_(
                        and_(JobRow.state == "QUEUED", JobRow.available_at <= moment),
                        and_(JobRow.state == "RUNNING", JobRow.lease_expires_at < moment),
                    )
                )
                .order_by(JobRow.created_at)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            if job is None:
                return None
            job.state = "RUNNING"
            job.attempts += 1
            job.lease_owner = owner
            job.lease_epoch += 1
            job.lease_expires_at = moment + self._lease
            return Lease(
                job.job_id, job.kind, dict(job.payload), owner, job.lease_epoch, job.attempts
            )

    def renew(self, lease: Lease) -> None:
        with self._db.session() as s:
            renewed = s.execute(
                update(JobRow)
                .where(
                    JobRow.job_id == lease.job_id,
                    JobRow.lease_epoch == lease.epoch,
                    JobRow.state == "RUNNING",
                )
                .values(lease_expires_at=now() + self._lease)
                .returning(JobRow.job_id)
            ).first()
        if renewed is None:
            raise LeaseLostError(f"Job {lease.job_id} was taken over by another worker.")

    @staticmethod
    def fence(session: Session, lease: Lease) -> JobRow:
        """Lock the job row and prove ownership. Call first in any transaction that records work."""
        job = session.scalar(select(JobRow).where(JobRow.job_id == lease.job_id).with_for_update())
        if job is None or job.lease_epoch != lease.epoch or job.state != "RUNNING":
            raise LeaseLostError(f"Job {lease.job_id} was taken over by another worker.")
        return job

    def succeed(self, lease: Lease, result: dict[str, Any] | None = None) -> None:
        with self._db.session() as s:
            job = self.fence(s, lease)
            job.state, job.result, job.finished_at = "SUCCEEDED", result, now()

    def fail(
        self,
        lease: Lease,
        error: dict[str, Any],
        *,
        retryable: bool,
        on_final: Callable[[Session], None] = lambda _: None,
    ) -> bool:
        """Record a failure. Returns True when the job was put back for another attempt.

        `on_final` runs in the same transaction once no attempt is left, so a job can never be
        finished while the run it belongs to still looks active.
        """
        with self._db.session() as s:
            job = self.fence(s, lease)
            job.error = error
            job.lease_owner = job.lease_expires_at = None
            if retryable and job.attempts < self._max_attempts:
                job.state = "QUEUED"
                job.available_at = now() + timedelta(seconds=2**job.attempts)
                return True
            job.state, job.finished_at = "FAILED", now()
            on_final(s)
            return False
