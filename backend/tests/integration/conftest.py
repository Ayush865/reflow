"""Runs inside the worker image: real Postgres, Nessie, MinIO, Iceberg and Spark. No fakes."""

import pytest
from sqlalchemy import delete, text

from reflow.domain.changes import ChangeRequest
from reflow.domain.runs.states import ACTIVE
from reflow.execution.queue import enqueue
from reflow.persistence.models import JobRow, KeyIndexRow
from reflow.services.container import Services
from reflow.services.planning import create_change, create_plan
from reflow.services.runs import create_run, get_run
from reflow.settings import get_settings
from reflow.spark.session import create_session
from reflow.worker.main import Worker

SEED = {"orders": 2000, "customers": 200}


def pytest_collection_modifyitems(items):
    for item in items:
        if "tests/integration" in str(item.path):
            item.add_marker(pytest.mark.integration)


@pytest.fixture(scope="session")
def services():
    services = Services(get_settings())
    services.sync_registry()
    return services


@pytest.fixture(scope="session")
def spark():
    return create_session(get_settings())


class Stack:
    """The worker's own job loop, driven one step at a time."""

    def __init__(self, services, spark):
        self.services, self.spark = services, spark
        self.worker = Worker(services, spark)

    def drain(self):
        while lease := self.worker._queue.claim("test"):
            self.worker.process(lease)

    def job(self, kind, payload):
        with self.services.db.session() as s:
            job_id = enqueue(s, kind, payload)
        self.drain()
        with self.services.db.session() as s:
            job = s.get_one(JobRow, job_id)
        assert job.state == "SUCCEEDED", job.error
        return job.result

    def demo(self, operation, **options):
        return self.job("demo", {"operation": operation, "options": options})

    def plan(self, **change):
        change.setdefault("reason", "integration test")
        row, _ = create_change(self.services, ChangeRequest.model_validate(change))
        return create_plan(self.services, row.change_id)[0]

    def start(self, plan, **kw):
        return create_run(self.services, plan.plan_id, approved_by="tester", **kw)[0]

    def run(self, plan, **kw):
        run = self.start(plan, **kw)
        self.drain()
        return self.refresh(run)

    def refresh(self, run):
        return get_run(self.services, run.run_id)

    @property
    def head(self):
        return self.services.nessie.head("main")

    def rows(self, table, ref="main"):
        from reflow.spark.session import Catalogs

        return self.spark.table(f"{Catalogs(self.spark, get_settings()).branch(ref)}.{table}")

    def fix_orders(self, day="2026-10-10"):
        return self.plan(
            change_type="SOURCE_PARTITION_CORRECTION",
            source_model="silver.orders",
            changed_partitions=[{"start": day, "end": day}],
        )


@pytest.fixture(scope="session")
def stack(services, spark):
    return Stack(services, spark)


@pytest.fixture(scope="session")
def seed_state(stack):
    """Seed once with Spark. Every test then starts from this exact catalog commit."""
    _finish_leftover_runs(stack)
    result = stack.demo("seed", reset=True, **SEED)
    return result["main"], result["indexes"]


def _finish_leftover_runs(stack):
    with stack.services.db.session() as s:
        s.execute(text("DELETE FROM jobs"))
        states = ", ".join(f"'{a.value}'" for a in ACTIVE)
        s.execute(text(f"UPDATE execution_runs SET state = 'CANCELLED' WHERE state IN ({states})"))


@pytest.fixture
def seeded(stack, seed_state):
    head, indexes = seed_state
    _finish_leftover_runs(stack)
    nessie = stack.services.nessie
    if nessie.head("main") != head:
        nessie.publish("main", nessie.head("main"), "main", head)
    with stack.services.db.session() as s:
        s.execute(text("UPDATE model_registry SET logic_timeline = NULL"))
        s.execute(delete(KeyIndexRow).where(KeyIndexRow.index_id.not_in(indexes)))
    return stack
