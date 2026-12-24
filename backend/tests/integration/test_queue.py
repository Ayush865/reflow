import threading
import time

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from reflow.domain.errors import LeaseLostError
from reflow.execution.queue import JobQueue, enqueue
from reflow.persistence.db import audit
from reflow.persistence.models import JobRow


@pytest.fixture
def jobs(services):
    with services.db.session() as s:
        s.execute(text("DELETE FROM jobs"))

    def add(n=1):
        with services.db.session() as s:
            return [enqueue(s, "test", {"n": i}) for i in range(n)]

    yield add
    with services.db.session() as s:
        s.execute(text("DELETE FROM jobs"))


def test_concurrent_workers_never_share_a_job(services, jobs):
    expected = set(jobs(20))
    queue, claimed, gate = JobQueue(services.db, 60, 3), [], threading.Barrier(5)

    def work(name):
        gate.wait()
        while lease := queue.claim(name):
            claimed.append(lease.job_id)

    threads = [threading.Thread(target=work, args=(f"w{i}",)) for i in range(5)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(claimed) == 20
    assert set(claimed) == expected


def test_expired_lease_is_taken_over_and_the_old_worker_is_fenced_out(services, jobs):
    jobs()
    queue = JobQueue(services.db, 0.2, 3)
    old = queue.claim("old")
    assert queue.claim("new") is None
    time.sleep(0.3)
    new = queue.claim("new")
    assert (new.job_id, new.epoch, new.attempts) == (old.job_id, old.epoch + 1, 2)
    for late_action in (
        lambda: queue.renew(old),
        lambda: queue.succeed(old),
        lambda: queue.fail(old, {}, retryable=True),
    ):
        with pytest.raises(LeaseLostError):
            late_action()
    queue.succeed(new)


def test_transient_failure_retries_with_a_delay_then_gives_up(services, jobs):
    (job_id,) = jobs()
    queue, finals = JobQueue(services.db, 60, 2), []
    assert queue.fail(queue.claim("w"), {"m": 1}, retryable=True, on_final=finals.append)
    assert queue.claim("w") is None, "the retry is delayed"
    with services.db.session() as s:
        s.execute(text("UPDATE jobs SET available_at = now()"))
    assert not queue.fail(queue.claim("w"), {"m": 2}, retryable=True, on_final=finals.append)
    assert len(finals) == 1
    with services.db.session() as s:
        assert s.get_one(JobRow, job_id).state == "FAILED"


@pytest.mark.parametrize("sql", ["UPDATE audit_events SET actor = 'x'", "DELETE FROM audit_events"])
def test_audit_trail_is_append_only(services, sql):
    with services.db.session() as s:
        audit(s, "test.event")
    with pytest.raises(DBAPIError, match="append-only"), services.db.session() as s:
        s.execute(text(sql))
