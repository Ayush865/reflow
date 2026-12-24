"""Execution, certification and publication, including the ways each can go wrong."""

import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import pytest
from pyspark.sql import functions as F
from sqlalchemy import select, text

from reflow.domain.errors import ConflictError, GateError, StaleHeadError
from reflow.execution import executor as executor_module
from reflow.persistence.models import (
    CertificateRow,
    DiffRow,
    MeasurementRow,
    ModelRow,
    RunRow,
    TaskRow,
    ValidationRow,
)
from reflow.services import runs as service
from reflow.services.planning import create_plan

DAILY = "gold.daily_customer_revenue"


def publish(stack, run):
    return service.publish_run(
        stack.services, run.run_id, actor="tester", acknowledge_warnings=True
    )


def failures(stack, run):
    with stack.services.db.session() as s:
        rows = s.scalars(select(ValidationRow).where(ValidationRow.run_id == run.run_id))
        return {(r.model_id, r.check_id) for r in rows if not r.passed}


def snapshot(stack, table, ref="main"):
    return sorted(map(str, stack.rows(table, ref).collect()))


def test_source_correction_end_to_end(seeded):
    day = "order_date = DATE'2026-10-10'"
    before = {t: snapshot(seeded, t) for t in ("silver.orders", DAILY)}
    refunds = seeded.rows("silver.orders").where(day).agg(F.sum("refunded_amount")).first()[0]
    assert refunds == 0, "the seeded defect"

    run = seeded.run(seeded.fix_orders())
    assert run.state == "READY_TO_PUBLISH", run.error
    assert before == {t: snapshot(seeded, t) for t in before}, "production changed before publish"

    published = publish(seeded, run)
    assert published.state == "PUBLISHED"
    assert seeded.head == run.candidate_hash
    refunds = seeded.rows("silver.orders").where(day).agg(F.sum("refunded_amount")).first()[0]
    assert refunds > 0
    with seeded.services.db.session() as s:
        body = s.get_one(CertificateRow, run.run_id).body
    assert body["certified"]
    assert body["catalog"]["published_hash"] == run.candidate_hash


def test_run_records_what_really_changed_and_what_it_really_cost(seeded):
    change = seeded.demo("correct-customer")["change_request"]
    run = seeded.run(seeded.plan(**change))
    with seeded.services.db.session() as s:
        diffs = s.scalars(select(DiffRow).where(DiffRow.run_id == run.run_id)).all()
        costs = s.scalars(select(MeasurementRow).where(MeasurementRow.run_id == run.run_id)).all()
    daily = [d for d in diffs if d.model_id == DAILY]
    assert len(daily) == 3
    for d in daily:
        # A full partition was replaced for the sake of one corrected row.
        assert (d.rows_changed["removed"], d.rows_changed["added"]) == (1, 1)
        assert d.after["rows"] > 1
        old, new = d.rows_changed["removed_example"], d.rows_changed["added_example"]
        assert {k for k in new if old[k] != new[k]} == {"region"}
        assert new["customer_id"] == "C101"
        assert isinstance(new["net_revenue"], str), "decimals must not become floats"
    assert len(costs) == 3
    for c in costs:
        figures = (
            c.estimated_bytes_read,
            c.estimated_seconds,
            c.actual_bytes_read,
            c.actual_seconds,
        )
        assert all(figures)


def test_logic_change_rebuilds_history_and_advances_the_timeline(seeded):
    plan = seeded.plan(
        change_type="TRANSFORMATION_LOGIC_CHANGE", source_model=DAILY, target_logic_version=2
    )
    assert [m["write"]["count"] for m in plan.document["models"]] == [91, 91, 3]
    run = seeded.run(plan)
    assert run.state == "READY_TO_PUBLISH", run.error
    publish(seeded, run)
    assert seeded.rows(DAILY).agg(F.sum("processing_fee")).first()[0] > 0
    with seeded.services.db.session() as s:
        assert s.get_one(ModelRow, DAILY).logic_timeline["default"] == 2


def test_scoped_logic_change_leaves_earlier_partitions_on_the_old_version(seeded):
    plan = seeded.plan(
        change_type="TRANSFORMATION_LOGIC_CHANGE",
        source_model=DAILY,
        target_logic_version=2,
        scope_override={
            "scope": {"type": "FROM_EFFECTIVE_DATE", "effective_from": "2026-11-20"},
            "reason": "The fee was introduced on 20 November.",
        },
    )
    run = seeded.run(plan)
    assert run.state == "READY_TO_PUBLISH", run.error
    publish(seeded, run)
    fees = seeded.rows(DAILY).groupBy((F.col("metric_date") >= "2026-11-20").alias("late"))
    assert {
        r["late"]: r["f"] > 0 for r in fees.agg(F.sum("processing_fee").alias("f")).collect()
    } == {
        True: True,
        False: False,
    }
    # A later correction must rebuild an old day with the old version.
    again = seeded.run(seeded.fix_orders())
    assert again.state == "READY_TO_PUBLISH", again.error


@pytest.mark.parametrize("fault", ["omit_partition", "drop_row"])
def test_injected_fault_fails_certification_and_cannot_be_published(seeded, fault):
    plan = seeded.plan(
        change_type="DIMENSION_ATTRIBUTE_CORRECTION",
        source_model="silver.customers",
        changed_keys=[{"customer_id": "C101"}],
        changed_columns=["region"],
    )
    seeded.demo("correct-customer")
    plan = create_plan(seeded.services, plan.change_id)[0]
    head = seeded.head
    run = seeded.run(plan, fault=fault)
    assert run.state == "FAILED"
    expected = {
        "omit_partition": (DAILY, "no_affected_partition_was_missed"),
        "drop_row": (DAILY, "rewritten_partitions_match_reference"),
    }[fault]
    assert expected in failures(seeded, run)
    with pytest.raises(GateError):
        publish(seeded, run)
    assert seeded.head == head
    with seeded.services.db.session() as s:
        body = s.get_one(CertificateRow, run.run_id).body
    assert (body["certified"], body["injected_fault"]) == (False, fault)


def test_a_stray_write_to_an_untouched_partition_fails_certification(seeded, monkeypatch):
    run = seeded.start(seeded.fix_orders())
    from reflow.spark.session import Catalogs

    catalog = Catalogs(seeded.spark, seeded.services.settings)
    stray = "DELETE FROM {}.silver.orders WHERE order_date = DATE'2026-09-05'"
    _fail_after(monkeypatch, 1, lambda: seeded.spark.sql(stray.format(catalog.branch(run.branch))))
    seeded.drain()
    assert seeded.refresh(run).state == "FAILED"
    failed = failures(seeded, run)
    assert ("silver.orders", "untouched_partitions_unchanged") in failed
    assert ("silver.orders", "no_affected_partition_was_missed") in failed


def test_bad_source_data_fails_quality_checks_although_execution_was_correct(seeded):
    seeded.demo("inject-bad-order")
    run = seeded.run(
        seeded.plan(
            change_type="SOURCE_PARTITION_CORRECTION",
            source_model="bronze.orders_raw",
            changed_partitions=[{"start": "2026-11-30", "end": "2026-11-30"}],
        )
    )
    assert run.state == "FAILED"
    failed = failures(seeded, run)
    assert ("silver.orders", "not_null") in failed
    assert not any(check == "rewritten_partitions_match_reference" for _, check in failed)


def test_an_older_uncorrected_defect_outside_the_plan_is_reported(seeded):
    """Rebuilding 30 November from bronze cannot certify a table still wrong on 10 October."""
    run = seeded.run(
        seeded.plan(
            change_type="SOURCE_PARTITION_CORRECTION",
            source_model="bronze.orders_raw",
            changed_partitions=[{"start": "2026-11-30", "end": "2026-11-30"}],
        )
    )
    assert run.state == "FAILED"
    with seeded.services.db.session() as s:
        row = s.scalar(
            select(ValidationRow).where(
                ValidationRow.run_id == run.run_id,
                ValidationRow.model_id == "silver.orders",
                ValidationRow.check_id == "no_affected_partition_was_missed",
            )
        )
    assert not row.passed
    assert [d["partition"] for d in row.measured["differences"]] == ["2026-10-10"]


# --- publication -------------------------------------------------------------------------------


def test_publish_is_refused_after_an_unrelated_production_commit(seeded):
    run = seeded.run(seeded.fix_orders())
    seeded.demo("add-customer")
    head = seeded.head
    with pytest.raises(StaleHeadError):
        publish(seeded, run)
    assert seeded.head == head
    assert seeded.refresh(run).state == "STALE"
    plan = service.replan(seeded.services, run.run_id, "tester")
    assert plan.supersedes == run.plan_id
    assert plan.base_hash == head


def test_replanning_a_ready_run_requires_that_production_moved(seeded):
    run = seeded.run(seeded.fix_orders())
    with pytest.raises(ConflictError, match="does not need"):
        service.replan(seeded.services, run.run_id, "tester")
    seeded.demo("add-customer")
    assert service.replan(seeded.services, run.run_id, "tester").base_hash == seeded.head
    assert seeded.refresh(run).state == "STALE"


def test_publish_finishes_its_bookkeeping_after_a_crash(seeded):
    """The catalog moved, then the process died before the database commit."""
    run = seeded.run(seeded.fix_orders())
    seeded.services.nessie.publish("main", run.base_hash, run.branch, run.candidate_hash)
    assert seeded.refresh(run).state == "READY_TO_PUBLISH"
    seeded.demo("add-customer")  # and production has even moved on since
    head = seeded.head
    assert publish(seeded, run).state == "PUBLISHED"
    assert seeded.head == head, "recovery must not move production again"
    assert publish(seeded, run).state == "PUBLISHED", "publishing twice is harmless"


def test_nothing_is_planned_or_rejected_over_an_interrupted_publish(seeded):
    """Production already has version 2, but the recorded logic versions still say 1."""
    run = seeded.run(
        seeded.plan(
            change_type="TRANSFORMATION_LOGIC_CHANGE", source_model=DAILY, target_logic_version=2
        )
    )
    seeded.services.nessie.publish("main", run.base_hash, run.branch, run.candidate_hash)
    for attempt in (
        seeded.fix_orders,
        lambda: service.reject_run(seeded.services, run.run_id, "tester", "changed my mind"),
        lambda: service.replan(seeded.services, run.run_id, "tester"),
    ):
        with pytest.raises(ConflictError, match="already in production"):
            attempt()
    assert publish(seeded, run).state == "PUBLISHED"
    assert seeded.services.registry().logic[DAILY].default == 2
    seeded.fix_orders()


def test_publish_is_refused_when_models_changed_after_certification(seeded, monkeypatch):
    run, head = seeded.run(seeded.fix_orders()), seeded.head
    edited = replace(seeded.services.registry(), fingerprint="edited")
    monkeypatch.setattr(seeded.services, "registry", lambda: edited)
    with pytest.raises(StaleHeadError, match="changed after the plan"):
        publish(seeded, run)
    assert seeded.head == head
    assert seeded.refresh(run).state == "STALE"


def test_logic_versions_survive_a_missing_manifest_and_a_reload(seeded, monkeypatch):
    services = seeded.services
    timeline = {"default": 2, "overrides": []}
    with services.db.session() as s:
        s.get_one(ModelRow, DAILY).logic_timeline = timeline
    full = services.registry()
    without = replace(full, models={m: v for m, v in full.models.items() if m != DAILY})
    monkeypatch.setattr(services, "registry", lambda: without)
    services.sync_registry()
    monkeypatch.undo()
    services.sync_registry()
    assert services.registry().logic[DAILY].default == 2


def test_retry_after_its_branch_was_cleaned_up_starts_over(seeded, monkeypatch):
    def broken():
        raise ConnectionError("object store went away")

    calls = _fail_after(monkeypatch, 1, broken)
    run = seeded.start(seeded.fix_orders())
    seeded.drain()
    nessie = seeded.services.nessie
    nessie.delete_branch(run.branch, nessie.head(run.branch))
    with seeded.services.db.session() as s:
        s.execute(text("UPDATE jobs SET available_at = now() WHERE state = 'QUEUED'"))
    seeded.drain()
    done = seeded.refresh(run)
    assert done.state == "READY_TO_PUBLISH", done.error
    # One finished, one broke, then all four again.
    assert len(calls) == 6


def test_publish_is_refused_when_a_lost_worker_commits_after_certification(seeded):
    run = seeded.run(seeded.fix_orders())
    from reflow.spark.session import Catalogs

    catalog = Catalogs(seeded.spark, seeded.services.settings).branch(run.branch)
    seeded.spark.sql(f"DELETE FROM {catalog}.silver.orders WHERE order_date = DATE'2026-10-10'")
    head = seeded.head
    with pytest.raises(GateError, match="after it was certified"):
        publish(seeded, run)
    assert seeded.head == head


def test_concurrent_publishes_move_production_once(seeded):
    run = seeded.run(seeded.fix_orders())
    with ThreadPoolExecutor(4) as pool:
        states = [f.result().state for f in [pool.submit(publish, seeded, run) for _ in range(4)]]
    assert states == ["PUBLISHED"] * 4
    with seeded.services.db.session() as s:
        n = s.scalar(
            text("SELECT count(*) FROM audit_events WHERE event='run.published' AND run_id=:r"),
            {"r": run.run_id},
        )
    assert n == 1


# --- starting, cancelling and resuming -----------------------------------------------------------


def test_one_plan_has_at_most_one_active_run(seeded):
    plan, gate = seeded.fix_orders(), threading.Barrier(4)

    def start():
        gate.wait()
        try:
            return seeded.start(plan).run_id
        except ConflictError:
            return None

    with ThreadPoolExecutor(4) as pool:
        ids = [f.result() for f in [pool.submit(start) for _ in range(4)]]
    assert len([i for i in ids if i]) == 1


def test_idempotency_key_returns_the_same_run(seeded):
    plan = seeded.fix_orders()
    first = seeded.start(plan, idempotency_key=plan.plan_id)
    assert seeded.start(plan, idempotency_key=plan.plan_id).run_id == first.run_id
    with pytest.raises(ConflictError):
        seeded.start(plan, idempotency_key=plan.plan_id, fault="drop_row")


def test_run_is_refused_when_production_moved_since_the_plan(seeded):
    plan = seeded.fix_orders()
    seeded.demo("add-customer")
    with pytest.raises(StaleHeadError):
        seeded.start(plan)


def test_queued_run_cancels_at_once(seeded):
    run = seeded.start(seeded.fix_orders())
    assert service.cancel_run(seeded.services, run.run_id, "tester").state == "CANCELLED"
    seeded.drain()
    assert seeded.refresh(run).state == "CANCELLED"


def _fail_after(monkeypatch, n, action):
    """Let `n` tasks finish, then run `action` in place of the next one."""
    real, calls = executor_module.recompute, []

    def wrapper(*args, **kw):
        calls.append(kw)
        if len(calls) == n + 1:
            action()
        return real(*args, **kw)

    monkeypatch.setattr(executor_module, "recompute", wrapper)
    return calls


def test_transient_failure_resumes_without_repeating_finished_tasks(seeded, monkeypatch):
    def broken():
        raise ConnectionError("object store went away")

    calls = _fail_after(monkeypatch, 1, broken)
    run = seeded.start(seeded.fix_orders())
    seeded.drain()
    assert seeded.refresh(run).state == "RUNNING", "the job waits for its next attempt"
    with seeded.services.db.session() as s:
        s.execute(text("UPDATE jobs SET available_at = now() WHERE state = 'QUEUED'"))
    seeded.drain()
    done = seeded.refresh(run)
    assert done.state == "READY_TO_PUBLISH", done.error
    with seeded.services.db.session() as s:
        tasks = s.scalars(
            select(TaskRow).where(TaskRow.run_id == run.run_id).order_by(TaskRow.seq)
        ).all()
    assert [t.attempt for t in tasks] == [1, 2] + [1] * (len(tasks) - 2)
    assert len(calls) == len(tasks) + 1


def test_deterministic_failure_is_final(seeded, monkeypatch):
    def broken():
        raise ValueError("cannot cast 'abc' to decimal")

    _fail_after(monkeypatch, 0, broken)
    run = seeded.run(seeded.fix_orders())
    assert run.state == "FAILED"
    assert not run.error["retryable"]
    with pytest.raises(ConflictError, match="not transient"):
        service.retry_run(seeded.services, run.run_id, "tester")


def test_running_run_cancels_at_the_next_task_boundary(seeded, monkeypatch):
    run = seeded.start(seeded.fix_orders())
    calls = _fail_after(
        monkeypatch, 0, lambda: service.cancel_run(seeded.services, run.run_id, "tester")
    )
    head = seeded.head
    seeded.drain()
    assert seeded.refresh(run).state == "CANCELLED"
    assert len(calls) == 1
    assert seeded.head == head


def test_run_goes_stale_when_production_moves_while_it_executes(seeded, monkeypatch):
    run = seeded.start(seeded.fix_orders())
    from reflow.spark.session import Catalogs

    catalog = Catalogs(seeded.spark, seeded.services.settings).branch("main")
    insert = (
        f"INSERT INTO {catalog}.silver.customers "
        "VALUES ('X1', 'Delhi', 'gold', current_timestamp())"
    )
    _fail_after(monkeypatch, 0, lambda: seeded.spark.sql(insert))
    seeded.drain()
    assert seeded.refresh(run).state == "STALE"


def test_crashed_attempts_do_not_loop_forever(seeded):
    run = seeded.start(seeded.fix_orders())
    with seeded.services.db.session() as s:
        s.execute(text("UPDATE jobs SET attempts = 3 WHERE state = 'QUEUED'"))
    seeded.drain()
    run = seeded.refresh(run)
    assert run.state == "FAILED"
    assert "Gave up" in run.error["message"]


def test_reset_is_refused_while_a_run_is_active(seeded):
    run = seeded.run(seeded.fix_orders())
    assert run.state == "READY_TO_PUBLISH"
    with pytest.raises(AssertionError, match="Finish or reject"):
        seeded.demo("seed", reset=True, orders=1000, customers=100)
    with seeded.services.db.session() as s:
        assert s.get_one(RunRow, run.run_id).state == "READY_TO_PUBLISH"
