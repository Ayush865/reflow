"""Whether production and Reflow's own records agree.

Publishing moves the catalog first and records it second. In between, or after a crash there, a run
is live although its state says READY_TO_PUBLISH, and the recorded logic versions are out of date.
"""

from sqlalchemy import select

from reflow.domain.errors import ConflictError
from reflow.domain.runs.states import RunState
from reflow.persistence.models import RunRow
from reflow.services.container import Services

ALREADY_LIVE = (
    "Run {} is already in production, but recording that was interrupted. Publish it again to "
    "finish."
)


def in_production(services: Services, run: RunRow, head: str | None = None) -> bool:
    """Whether the catalog already moved to this run's candidate, whatever its state says."""
    if run.candidate_hash is None:
        return False
    branch = services.settings.production_branch
    head = head or services.nessie.head(branch)
    return head == run.candidate_hash or (
        head != run.base_hash and services.nessie.contains(branch, run.candidate_hash)
    )


def require_no_interrupted_publish(services: Services, head: str) -> None:
    """Planning now would use logic versions that production no longer has."""
    with services.db.session() as s:
        ready = s.scalars(select(RunRow).where(RunRow.state == RunState.READY_TO_PUBLISH.value))
        for run in ready:
            if in_production(services, run, head):
                raise ConflictError(ALREADY_LIVE.format(run.run_id), run_id=run.run_id)
