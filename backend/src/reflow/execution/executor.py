"""Run a plan on its candidate branch, certify it, and leave it ready for a human to publish."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from pyspark.sql import SparkSession
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from reflow.certification.certificate import issue_certificate
from reflow.certification.checks import (
    CheckResult,
    metric_diff,
    quality_checks,
    reference_checks,
    row_changes,
    schema_check,
    tables_check,
    untouched_check,
)
from reflow.certification.oracle import Oracle, compare
from reflow.domain.errors import ReflowError
from reflow.domain.impact.partitions import Grain, PartitionSet
from reflow.domain.logic import LogicTimeline
from reflow.domain.planning.document import Partitions, PlanDocument
from reflow.domain.runs.states import RunState
from reflow.execution.queue import JobQueue, Lease
from reflow.persistence.models import (
    DiffRow,
    LogRow,
    MeasurementRow,
    RunRow,
    TaskRow,
    ValidationRow,
    now,
)
from reflow.registry.loader import Registry
from reflow.registry.manifest import Severity
from reflow.services.container import Services
from reflow.services.runs import lock_run, set_state
from reflow.spark.recompute import recompute
from reflow.spark.session import Catalogs

log = logging.getLogger("reflow.executor")


NO_CHANGES = {"removed": 0, "added": 0, "removed_example": None, "added_example": None}


class Cancelled(Exception):
    """The user asked to stop. Raised only at a task boundary."""


class ProductionMoved(Exception):
    pass


class RunExecutor:
    def __init__(
        self,
        services: Services,
        spark: SparkSession,
        lease: Lease,
        check_lease: Callable[[], None],
        run_id: str,
    ) -> None:
        self._services = services
        self._db = services.db
        self._nessie = services.nessie
        self._spark = spark
        self._catalogs = Catalogs(spark, services.settings)
        self._lease = lease
        self._check_lease = check_lease
        self._run_id = run_id

    def execute(self) -> dict[str, Any]:
        try:
            run = self._start()
            if run is None:
                return {"skipped": True}
            document = PlanDocument.model_validate(run.document)
            registry = self._services.registry()
            if registry.fingerprint != document.registry_fingerprint:
                raise ReflowError("Models or transform code changed after this run was approved.")
            timelines = {
                m: LogicTimeline.from_json(t, registry.models[m].partition_type)
                for m, t in document.logic.items()
            }
            if run.state == RunState.RUNNING:
                self._prepare_branch(run)
                self._run_tasks(run, document, registry, timelines)
            self._certify(run, document, registry, timelines)
        except Cancelled:
            with self._db.session() as s:
                JobQueue.fence(s, self._lease)
                run = lock_run(s, self._run_id)
                set_state(s, run, RunState.CANCELLED)
                issue_certificate(s, run)
            self.log("Cancelled. Production was not touched.")
        except ProductionMoved as moved:
            with self._db.session() as s:
                JobQueue.fence(s, self._lease)
                run = lock_run(s, self._run_id)
                run.error = {"code": "stale_main_head", "message": str(moved), "retryable": False}
                set_state(s, run, RunState.STALE)
                issue_certificate(s, run)
            self.log(str(moved), "WARNING")
        return {"run_id": self._run_id}

    # --- lifecycle ---------------------------------------------------------------------------

    def _start(self) -> RunRow | None:
        with self._db.session() as s:
            JobQueue.fence(s, self._lease)
            run = lock_run(s, self._run_id)
            if run.state == RunState.QUEUED:
                set_state(s, run, RunState.RUNNING)
            elif run.state not in (RunState.RUNNING, RunState.VALIDATING):
                return None  # cancelled while queued, or already finished
        if self._lease.attempts > 1:
            self.log(f"Resuming, attempt {self._lease.attempts}. Finished tasks are kept.")
        return run

    def log(self, message: str, level: str = "INFO", task_id: str | None = None, **f: Any) -> None:
        extra = {
            "run_id": self._run_id,
            "task_id": task_id,
            "branch_name": f"reflow/{self._run_id}",
        }
        log.log(getattr(logging, level), message, extra={**extra, "model_id": f.get("model_id")})
        with self._db.session() as s:
            s.add(
                LogRow(run_id=self._run_id, task_id=task_id, level=level, message=message, fields=f)
            )

    def _boundary(self) -> None:
        """Between units of work: still our job, not cancelled, production where we left it."""
        self._check_lease()
        with self._db.session() as s:
            JobQueue.fence(s, self._lease)
            run = s.get_one(RunRow, self._run_id)
            if run.cancel_requested:
                raise Cancelled
        head = self._nessie.head(self._services.settings.production_branch)
        if head != run.base_hash:
            raise ProductionMoved(
                f"Production moved from {run.base_hash[:12]} to {head[:12]} while this run was in "
                "progress, so its result could not be published. Create a new plan."
            )

    def _prepare_branch(self, run: RunRow) -> None:
        if self._nessie.find(run.branch) is None:
            self._nessie.create_branch(
                run.branch, self._services.settings.production_branch, run.base_hash
            )
            # The branch may be gone because an old failed run was cleaned up before this retry.
            # What its finished tasks wrote went with it.
            with self._db.session() as s:
                JobQueue.fence(s, self._lease)
                s.execute(
                    update(TaskRow).where(TaskRow.run_id == run.run_id).values(state="PENDING")
                )
            self.log(f"Created branch {run.branch} at {run.base_hash[:12]}.")

    # --- tasks -------------------------------------------------------------------------------

    def _run_tasks(
        self,
        run: RunRow,
        document: PlanDocument,
        registry: Registry,
        timelines: dict[str, LogicTimeline],
    ) -> None:
        catalog = self._catalogs.branch(run.branch)
        # A model may read partitions that an earlier task of this run creates.
        known = {m.model_id: m.known.to_set().union(m.rewrite.to_set()) for m in document.models}
        facts = self._services.metadata.facts(run.base_hash, registry.models.values())
        known = {m: known.get(m, f.partitions) for m, f in facts.items()}
        with self._db.session() as s:
            tasks = list(
                s.scalars(select(TaskRow).where(TaskRow.run_id == run.run_id).order_by(TaskRow.seq))
            )
        for task in tasks:
            if task.state == "SUCCEEDED":
                continue
            self._boundary()
            outputs = Partitions.model_validate(task.partitions).to_set()
            with self._db.session() as s:
                JobQueue.fence(s, self._lease)
                row = s.get_one(TaskRow, task.task_id)
                row.state, row.started_at, row.error = "RUNNING", now(), None
                row.attempt += 1
            self.log(
                f"Rebuilding {task.model_id}: {outputs.describe()}",
                task_id=task.task_id,
                model_id=task.model_id,
            )
            try:
                outcome = recompute(
                    self._spark,
                    catalog,
                    registry,
                    registry.models[task.model_id],
                    outputs,
                    known,
                    timelines[task.model_id],
                    document.horizon,
                    {"task_id": task.task_id, "run_id": run.run_id},
                    drop_row=run.fault == "drop_row" and task.seq == 1,
                )
            except Exception as exc:
                with self._db.session() as s:
                    JobQueue.fence(s, self._lease)
                    row = s.get_one(TaskRow, task.task_id)
                    row.state, row.error, row.finished_at = "FAILED", str(exc)[:2000], now()
                raise
            with self._db.session() as s:
                JobQueue.fence(s, self._lease)
                row = s.get_one(TaskRow, task.task_id)
                row.state, row.finished_at = "SUCCEEDED", now()
                row.commit_hash = self._nessie.head(run.branch)
                row.metrics, row.input_snapshots = outcome.metrics, outcome.input_snapshots
            m = outcome.metrics
            self.log(
                f"Wrote {m['rows_written']} rows in {m['files_written']} file(s), {m['seconds']}s.",
                task_id=task.task_id,
                model_id=task.model_id,
                **m,
            )
        with self._db.session() as s:
            JobQueue.fence(s, self._lease)
            _record_measurements(s, run.run_id, document)
            set_state(s, lock_run(s, run.run_id), RunState.VALIDATING)

    # --- certification -----------------------------------------------------------------------

    def _certify(
        self,
        run: RunRow,
        document: PlanDocument,
        registry: Registry,
        timelines: dict[str, LogicTimeline],
    ) -> None:
        self._boundary()
        # Everything below reads this one commit, so a late write from a lost worker cannot be
        # certified by accident. It is caught by comparing the branch head again at the end.
        candidate_hash = self._nessie.head(run.branch)
        base = self._catalogs.pinned(run.base_hash)
        candidate = self._catalogs.pinned(candidate_hash, run.branch)
        metadata = self._services.metadata
        facts_before = metadata.facts(run.base_hash, registry.models.values())
        facts_after = metadata.facts(candidate_hash, registry.models.values(), run.branch)
        planned = [m for m in document.models if m.recompute]
        results: list[CheckResult] = [
            tables_check(
                {registry.models[m.model_id].table_identifier for m in planned},
                self._nessie.changed_tables(run.base_hash, candidate_hash),
            )
        ]
        diffs: list[DiffRow] = []
        for m in planned:
            self._boundary()
            model, rewritten = registry.models[m.model_id], m.rewrite.to_set()
            self.log(f"Checking {m.model_id}.", model_id=m.model_id)
            results.append(
                untouched_check(
                    model,
                    rewritten,
                    metadata.data_files(metadata.pinned(run.base_hash), model),
                    metadata.data_files(metadata.pinned(candidate_hash, run.branch), model),
                )
            )
            results.append(
                schema_check(
                    model,
                    facts_before[m.model_id].version.column_types,
                    facts_after[m.model_id].version.column_types,
                )
            )
            results += quality_checks(self._spark, registry, model, candidate, base, rewritten)
            changes = row_changes(self._spark, model, candidate, base, rewritten)
            for partition, before, after in metric_diff(
                self._spark, model, candidate, base, rewritten
            ):
                diffs.append(
                    DiffRow(
                        run_id=run.run_id,
                        model_id=m.model_id,
                        partition=partition,
                        before=before,
                        after=after,
                        rows_changed=changes.get(partition, NO_CHANGES),
                    )
                )
        results += self._compare_with_reference(
            document, registry, timelines, base, candidate, facts_after
        )
        self._boundary()
        if self._nessie.head(run.branch) != candidate_hash:
            raise ReflowError("The candidate branch changed while it was being certified.")

        failed = [r for r in results if not r.passed and r.severity is Severity.BLOCKER]
        with self._db.session() as s:
            JobQueue.fence(s, self._lease)
            row = lock_run(s, run.run_id)
            s.execute(delete(ValidationRow).where(ValidationRow.run_id == run.run_id))
            s.execute(delete(DiffRow).where(DiffRow.run_id == run.run_id))
            s.add_all(_validation_row(run.run_id, r) for r in results)
            s.add_all(diffs)
            row.candidate_hash = candidate_hash
            if failed:
                names = ", ".join(sorted({f"{r.model_id}/{r.check_id}" for r in failed}))
                row.error = {
                    "code": "validation_failed",
                    "message": f"{len(failed)} blocking check(s) failed: {names}",
                    "retryable": False,
                }
                set_state(s, row, RunState.FAILED, failed=len(failed))
            else:
                set_state(s, row, RunState.READY_TO_PUBLISH, candidate=candidate_hash)
            issue_certificate(s, row)
        passed = sum(r.passed for r in results)
        self.log(
            f"{passed} of {len(results)} checks passed. "
            + ("Publication is blocked." if failed else "Ready to publish."),
            "WARNING" if failed else "INFO",
        )

    def _compare_with_reference(
        self,
        document: PlanDocument,
        registry: Registry,
        timelines: dict[str, LogicTimeline],
        base: str,
        candidate: str,
        facts_after: Any,
    ) -> list[CheckResult]:
        self.log("Recomputing the full reference, without using the plan or any index.")
        change = document.change
        source = registry.models[change.source_model]
        dated = change.changed_partitions and source.partition_type is Grain.DAY
        until = change.partitions(source.partition_type).last if dated else None
        rewrites = {m.model_id: m.rewrite.to_set() for m in document.models}
        oracle = Oracle(self._spark, registry, base, timelines)
        out: list[CheckResult] = []
        try:
            for model_id, reference in oracle.build(change.source_model, until).items():
                self._boundary()
                model = registry.models[model_id]
                rewritten = rewrites.get(model_id, PartitionSet(model.partition_type))
                table = self._spark.table(f"{candidate}.{model.table_identifier}")
                comparison = compare(model, table, reference, len(facts_after[model_id].partitions))
                out += reference_checks(comparison, rewritten)
                differ = len(comparison.differences)
                self.log(
                    f"{model_id}: {comparison.candidate_rows} candidate rows against "
                    f"{comparison.reference_rows} reference rows, {differ} partition(s) differ.",
                    "WARNING" if differ else "INFO",
                    model_id=model_id,
                )
        finally:
            oracle.close()
        return out


def _validation_row(run_id: str, r: CheckResult) -> ValidationRow:
    return ValidationRow(
        run_id=run_id,
        model_id=r.model_id,
        check_id=r.check_id,
        category=r.category,
        severity=r.severity.value,
        passed=r.passed,
        summary=r.summary,
        measured=r.measured,
        expected=r.expected,
    )


def _record_measurements(s: Session, run_id: str, document: PlanDocument) -> None:
    totals: dict[str, dict[str, float]] = {}
    for task in s.scalars(select(TaskRow).where(TaskRow.run_id == run_id)):
        into = totals.setdefault(task.model_id, {})
        for key in ("seconds", "bytes_scanned", "bytes_written", "rows_written"):
            into[key] = into.get(key, 0) + (task.metrics or {})[key]
    s.execute(delete(MeasurementRow).where(MeasurementRow.run_id == run_id))
    for model in document.models:
        if not model.recompute or model.model_id not in totals:
            continue
        actual = totals[model.model_id]
        chosen = next(e for e in model.estimates if e.strategy is model.strategy)
        s.add(
            MeasurementRow(
                run_id=run_id,
                model_id=model.model_id,
                strategy=chosen.strategy.value,
                estimated_seconds=chosen.seconds,
                unscaled_seconds=chosen.unscaled_seconds,
                actual_seconds=round(actual["seconds"], 3),
                estimated_bytes_read=chosen.read.bytes if chosen.read else None,
                actual_bytes_read=int(actual["bytes_scanned"]),
                estimated_bytes_written=chosen.written.bytes if chosen.written else None,
                actual_bytes_written=int(actual["bytes_written"]),
                rows_written=int(actual["rows_written"]),
            )
        )
