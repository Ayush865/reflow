"""Run lifecycle: approve, cancel, retry, reject, re-plan and the gated publish."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from reflow.certification.certificate import issue_certificate
from reflow.domain.errors import (
    ConflictError,
    GateError,
    InvalidTransitionError,
    NotFoundError,
    ReflowError,
    StaleHeadError,
)
from reflow.domain.fingerprint import fingerprint
from reflow.domain.impact.partitions import PartitionSet
from reflow.domain.planning.document import Partitions, PlanDocument
from reflow.domain.planning.planner import PlanningMode
from reflow.domain.runs.states import ACTIVE, RunState, check_transition
from reflow.execution.queue import enqueue
from reflow.index.service import required_indexes
from reflow.persistence.db import audit
from reflow.persistence.models import (
    ModelRow,
    PlanRow,
    RunRow,
    TaskRow,
    ValidationRow,
    new_id,
    now,
)
from reflow.services.container import Services
from reflow.services.planning import create_plan, get_plan, runnable_document
from reflow.services.production import ALREADY_LIVE, in_production

TERMINAL = {
    RunState.PUBLISHED,
    RunState.FAILED,
    RunState.CANCELLED,
    RunState.STALE,
    RunState.REJECTED,
}
FAULTS = ("omit_partition", "drop_row")


def set_state(
    session: Session, run: RunRow, target: RunState, actor: str = "system", **data: Any
) -> None:
    check_transition(RunState(run.state), target)
    previous, run.state = run.state, target.value
    run.finished_at = now() if target in TERMINAL else None
    audit(
        session,
        f"run.{target.value.lower()}",
        actor=actor,
        plan_id=run.plan_id,
        run_id=run.run_id,
        previous=previous,
        **data,
    )


def lock_run(session: Session, run_id: str) -> RunRow:
    run = session.scalar(select(RunRow).where(RunRow.run_id == run_id).with_for_update())
    if run is None:
        raise NotFoundError(f"Run '{run_id}' does not exist.")
    return run


def _omit_partition(document: PlanDocument) -> PlanDocument:
    """Simulate a planner bug: forget one affected partition, consistently, everywhere.

    The executor, the untouched-partition check and the diff all believe the smaller plan. Only a
    reference that ignores the plan can notice.
    """
    broken = document.model_copy(deep=True)
    for model in broken.models:
        write = model.write.to_set()
        if not model.recompute or len(write) < 2:
            continue
        victim = PartitionSet.from_values(write.grain, [write.last])

        def without(p: Partitions, victim: PartitionSet = victim) -> Partitions:
            return Partitions.of(p.to_set().difference(victim))

        model.write, model.rewrite = without(model.write), without(model.rewrite)
        model.contract = without(model.contract)
        model.tasks = [t for t in map(without, model.tasks) if t.count]
        return broken
    raise ConflictError("This plan has no model with two partitions, so none can be omitted.")


def create_run(
    services: Services,
    plan_id: str,
    *,
    approved_by: str,
    idempotency_key: str | None = None,
    fault: str | None = None,
) -> tuple[RunRow, bool]:
    """Approve a plan and queue it. Never publishes."""
    if idempotency_key:
        with services.db.session() as s:
            existing = s.scalar(select(RunRow).where(RunRow.idempotency_key == idempotency_key))
        if existing:
            if (existing.plan_id, existing.fault) != (plan_id, fault):
                raise ConflictError("This Idempotency-Key was used for a different run.")
            return existing, False
    if fault is not None and not services.settings.demo_mode:
        raise ReflowError("Fault injection is only available in demo mode.")
    if fault is not None and fault not in FAULTS:
        raise ReflowError(f"Unknown fault '{fault}'. Choose one of {list(FAULTS)}.")

    plan = get_plan(services, plan_id)
    document = runnable_document(plan)
    head = services.nessie.head(services.settings.production_branch)
    if head != plan.base_hash:
        raise StaleHeadError(
            "Production changed after this plan was made. Create a new plan before running.",
            base_hash=plan.base_hash,
            current_hash=head,
        )
    if services.registry().fingerprint != plan.registry_fingerprint:
        raise ConflictError(
            "Models, contracts or transform code changed after this plan was made. Create a new "
            "plan before running."
        )
    executed = _omit_partition(document) if fault == "omit_partition" else document

    run_id = new_id("run")
    run_fingerprint = fingerprint([plan.plan_fingerprint, plan.base_hash, fault])
    try:
        with services.db.session() as s:
            run = RunRow(
                run_id=run_id,
                plan_id=plan_id,
                state=RunState.CREATED.value,
                run_fingerprint=run_fingerprint,
                idempotency_key=idempotency_key,
                branch=f"reflow/{run_id}",
                base_hash=plan.base_hash,
                approved_by=approved_by,
                fault=fault,
                document=executed.model_dump(mode="json"),
            )
            s.add(run)
            s.flush()
            seq = 0
            for model in executed.models:
                for part in model.tasks:
                    seq += 1
                    s.add(
                        TaskRow(
                            task_id=f"{run_id}_t{seq:04d}",
                            run_id=run_id,
                            seq=seq,
                            model_id=model.model_id,
                            partitions=part.model_dump(mode="json"),
                        )
                    )
            audit(s, "run.created", actor=approved_by, plan_id=plan_id, run_id=run_id, fault=fault)
            set_state(s, run, RunState.PLANNED)
            set_state(s, run, RunState.APPROVED, approved_by)
            set_state(s, run, RunState.QUEUED)
            enqueue(s, "execute_run", {"run_id": run_id})
    except IntegrityError as exc:
        with services.db.session() as s:
            active = s.scalar(
                select(RunRow).where(
                    RunRow.run_fingerprint == run_fingerprint,
                    RunRow.state.in_([a.value for a in ACTIVE]),
                )
            )
        if active is None:
            raise
        raise ConflictError(
            f"This plan already has an active run, {active.run_id}.", run_id=active.run_id
        ) from exc
    return get_run(services, run_id), True


def get_run(services: Services, run_id: str) -> RunRow:
    with services.db.session() as s:
        run = s.get(RunRow, run_id)
    if run is None:
        raise NotFoundError(f"Run '{run_id}' does not exist.")
    return run


def cancel_run(services: Services, run_id: str, actor: str) -> RunRow:
    """Queued runs stop now. Running ones stop at the next task boundary."""
    with services.db.session() as s:
        run = lock_run(s, run_id)
        if run.state == RunState.QUEUED:
            set_state(s, run, RunState.CANCELLED, actor)
        elif run.state in (RunState.RUNNING, RunState.VALIDATING):
            if not run.cancel_requested:
                run.cancel_requested = True
                audit(s, "run.cancel_requested", actor=actor, run_id=run_id, plan_id=run.plan_id)
        else:
            raise InvalidTransitionError(f"A run in state {run.state} cannot be cancelled.")
    return get_run(services, run_id)


def retry_run(services: Services, run_id: str, actor: str) -> RunRow:
    """Resume after a transient failure. Finished tasks are kept."""
    with services.db.session() as s:
        run = lock_run(s, run_id)
        if run.state != RunState.FAILED:
            raise InvalidTransitionError(f"Only a failed run can be retried, not {run.state}.")
        if not (run.error or {}).get("retryable"):
            raise ConflictError(
                "This failure is not transient, so repeating the same run would repeat it. "
                "Fix the cause and create a new plan."
            )
        run.error, run.cancel_requested = None, False
        set_state(s, run, RunState.QUEUED, actor, retry=True)
        enqueue(s, "execute_run", {"run_id": run_id})
    return get_run(services, run_id)


def reject_run(services: Services, run_id: str, actor: str, reason: str) -> RunRow:
    with services.db.session() as s:
        run = lock_run(s, run_id)
        if run.state == RunState.READY_TO_PUBLISH and in_production(services, run):
            raise ConflictError(ALREADY_LIVE.format(run_id), run_id=run_id)
        set_state(s, run, RunState.REJECTED, actor, reason=reason)
        issue_certificate(s, run)
    return get_run(services, run_id)


def replan(services: Services, run_id: str, actor: str) -> PlanRow:
    """A fresh, immutable plan for the same change against today's production."""
    head = services.nessie.head(services.settings.production_branch)
    with services.db.session() as s:
        run = lock_run(s, run_id)
        if run.state == RunState.READY_TO_PUBLISH and head != run.base_hash:
            if in_production(services, run):
                raise ConflictError(ALREADY_LIVE.format(run_id), run_id=run_id)
            set_state(s, run, RunState.STALE, actor, base=run.base_hash, current=head)
            issue_certificate(s, run)
        if run.state not in (
            RunState.STALE,
            RunState.FAILED,
            RunState.CANCELLED,
            RunState.REJECTED,
        ):
            raise InvalidTransitionError(f"A run in state {run.state} does not need a new plan.")
    old = get_plan(services, run.plan_id)
    plan, _ = create_plan(
        services, old.change_id, PlanningMode(old.mode), supersedes=old.plan_id, actor=actor
    )
    return plan


def publish_blockers(
    services: Services, run: RunRow, results: list[ValidationRow], acknowledged: bool
) -> list[str]:
    """Every reason the gate is shut. Evaluated on the server, whatever the client believes."""
    reasons = []
    if not any(r.category == "certification" for r in results):
        reasons.append("The run has no correctness certification.")
    failed = [r for r in results if not r.passed]
    blocking = [
        r
        for r in failed
        if r.severity == "BLOCKER"
        or (r.severity == "WARNING" and services.settings.warnings_block_publish)
    ]
    reasons += [f"{r.model_id}: {r.check_id} failed. {r.summary}" for r in blocking]
    document = PlanDocument.model_validate(run.document)
    warnings = [r for r in failed if r.severity == "WARNING"]
    if (warnings or document.warnings) and not acknowledged:
        count = len(warnings) + len(document.warnings)
        reasons.append(f"{count} warning(s) must be acknowledged.")
    return reasons


def publish_run(
    services: Services, run_id: str, *, actor: str, acknowledge_warnings: bool = False
) -> RunRow:
    """Move production to the certified commit, or refuse.

    Moving the catalog and recording it are two systems, so they cannot be one transaction. The
    catalog move is the commit point. If the process dies in between, calling publish again finds
    the certified commit already in production's history and only finishes the bookkeeping.
    """
    settings, nessie = services.settings, services.nessie
    stale: str | None = None
    with services.db.session() as s:
        run = lock_run(s, run_id)
        if run.state == RunState.PUBLISHED:
            return run
        if run.state != RunState.READY_TO_PUBLISH:
            raise GateError(
                f"Only a run that is READY_TO_PUBLISH can be published, not {run.state}."
            )
        results = list(s.scalars(select(ValidationRow).where(ValidationRow.run_id == run_id)))
        reasons = publish_blockers(services, run, results, acknowledge_warnings)
        if reasons:
            raise GateError("The publish gate is closed. " + " ".join(reasons), reasons=reasons)
        candidate = run.candidate_hash
        assert candidate is not None

        head = nessie.head(settings.production_branch)
        already = in_production(services, run, head)
        if not already and (
            services.registry().fingerprint
            != PlanDocument.model_validate(run.document).registry_fingerprint
        ):
            stale = "Models, contracts, transform code or logic versions changed after the plan."
        if not already and not stale:
            branch_head = nessie.head(run.branch)
            if branch_head != candidate:
                raise GateError(
                    "The candidate branch received a commit after it was certified, so the "
                    "certificate no longer describes it.",
                    certified=candidate,
                    branch_head=branch_head,
                )
            try:
                nessie.publish(settings.production_branch, run.base_hash, run.branch, candidate)
            except StaleHeadError as exc:
                stale = exc.message
        if stale:
            current = nessie.head(settings.production_branch)
            run.error = {"code": StaleHeadError.code, "message": stale, "retryable": False}
            set_state(s, run, RunState.STALE, actor, base=run.base_hash, current=current)
            issue_certificate(s, run)
        else:
            _finish_publish(services, s, run, actor, acknowledge_warnings, recovered=already)
    if stale:
        raise StaleHeadError(
            stale + " Re-plan against current production.",
            run_id=run_id,
            base_hash=run.base_hash,
        )
    return get_run(services, run_id)


def _finish_publish(
    services: Services, s: Session, run: RunRow, actor: str, acknowledged: bool, *, recovered: bool
) -> None:
    document = PlanDocument.model_validate(run.document)
    run.published_hash, run.published_at = run.candidate_hash, now()
    set_state(
        s,
        run,
        RunState.PUBLISHED,
        actor,
        base=run.base_hash,
        published=run.published_hash,
        warnings_acknowledged=acknowledged,
        recovered=recovered,
    )
    for model_id, timeline in document.logic.items():
        row = s.get(ModelRow, model_id)
        if row is not None and row.logic_timeline != timeline:
            audit(
                s,
                "model.logic_advanced",
                actor=actor,
                run_id=run.run_id,
                model_id=model_id,
                before=row.logic_timeline,
                after=timeline,
            )
            row.logic_timeline = timeline
    rewritten = {m.model_id: m for m in document.models if m.recompute}
    for model_id, columns in required_indexes(services.registry()):
        if model_id in rewritten:
            enqueue(
                s,
                "build_index",
                {
                    "model_id": model_id,
                    "columns": list(columns),
                    "after_run": run.run_id,
                    "catalog_hash": run.published_hash,
                },
            )
    issue_certificate(s, run)
