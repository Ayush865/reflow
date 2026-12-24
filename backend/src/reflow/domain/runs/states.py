"""Run lifecycle. Every transition the system may make is listed here; anything else is refused."""

from __future__ import annotations

from enum import StrEnum

from reflow.domain.errors import InvalidTransitionError


class RunState(StrEnum):
    CREATED = "CREATED"
    PLANNED = "PLANNED"
    APPROVED = "APPROVED"
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    VALIDATING = "VALIDATING"
    READY_TO_PUBLISH = "READY_TO_PUBLISH"
    PUBLISHED = "PUBLISHED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    STALE = "STALE"
    REJECTED = "REJECTED"


S = RunState
TRANSITIONS: dict[RunState, frozenset[RunState]] = {
    S.CREATED: frozenset({S.PLANNED}),
    S.PLANNED: frozenset({S.APPROVED, S.REJECTED}),
    S.APPROVED: frozenset({S.QUEUED}),
    S.QUEUED: frozenset({S.RUNNING, S.CANCELLED, S.FAILED, S.STALE}),
    S.RUNNING: frozenset({S.VALIDATING, S.FAILED, S.CANCELLED, S.STALE}),
    S.VALIDATING: frozenset({S.READY_TO_PUBLISH, S.FAILED, S.CANCELLED, S.STALE}),
    S.READY_TO_PUBLISH: frozenset({S.PUBLISHED, S.STALE, S.REJECTED}),
    S.FAILED: frozenset({S.QUEUED}),  # retry, only when the recorded error is retryable
    S.PUBLISHED: frozenset(),
    S.CANCELLED: frozenset(),
    S.STALE: frozenset(),
    S.REJECTED: frozenset(),
}
ACTIVE = frozenset(
    {S.CREATED, S.PLANNED, S.APPROVED, S.QUEUED, S.RUNNING, S.VALIDATING, S.READY_TO_PUBLISH}
)
"""States in which a second run of the same plan would be duplicate work."""


def check_transition(current: RunState, target: RunState) -> None:
    if target not in TRANSITIONS[current]:
        raise InvalidTransitionError(
            f"A run cannot go from {current.value} to {target.value}.",
            current=current.value,
            target=target.value,
        )
