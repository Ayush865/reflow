"""Worker process: claims jobs, keeps their leases alive, and classifies failures."""

from __future__ import annotations

import logging
import signal
import socket
import threading
import time
from datetime import datetime, timedelta
from typing import Any
from uuid import uuid4

from pyspark.sql import SparkSession
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from reflow.domain.errors import LeaseLostError, ReflowError
from reflow.domain.runs.states import RunState
from reflow.execution.executor import RunExecutor
from reflow.execution.queue import JobQueue, Lease
from reflow.log import configure
from reflow.persistence.models import RunRow, WorkerRow, now
from reflow.services.container import Services
from reflow.services.demo_jobs import DemoJobs
from reflow.services.index_jobs import build_index
from reflow.services.runs import TERMINAL, lock_run, set_state
from reflow.settings import get_settings
from reflow.spark.session import create_session

log = logging.getLogger("reflow.worker")

# Substrings of JVM failures that come from the network or a dependency, not from the data.
TRANSIENT = (
    "UnknownHostException",
    "ConnectException",
    "SocketTimeoutException",
    "SocketException",
    "NoHttpResponseException",
    "Connection reset",
    "Connection refused",
    "ServiceUnavailableException",
    "ServiceFailureException",
    "SdkClientException",
    "SparkContext was shut down",
)
CLEANUP_EVERY = timedelta(hours=1)


def describe_failure(exc: BaseException) -> dict[str, Any]:
    if isinstance(exc, ReflowError):
        return {"code": exc.code, "message": exc.message, "retryable": exc.retryable}
    text = str(exc)
    transient = isinstance(exc, OperationalError | ConnectionError | TimeoutError) or any(
        t in text for t in TRANSIENT
    )
    first = text.strip().splitlines()[0] if text.strip() else type(exc).__name__
    return {
        "code": "infrastructure_error" if transient else "spark_job_error",
        "message": f"{type(exc).__name__}: {first}"[:1000],
        "retryable": transient,
    }


class Heartbeat:
    """Renews one lease from its own thread. Work must call `check` before it writes."""

    def __init__(self, queue: JobQueue, lease: Lease, every: float, grace: float) -> None:
        self._queue, self._lease = queue, lease
        self._every, self._grace = every, grace
        self._renewed = time.monotonic()
        self._lost = False
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def _loop(self) -> None:
        while not self._stop.wait(self._every):
            try:
                self._queue.renew(self._lease)
                self._renewed = time.monotonic()
            except LeaseLostError:
                self._lost = True
                return
            except Exception:
                log.warning("Could not renew a lease; will try again.", exc_info=True)

    def check(self) -> None:
        if self._lost or time.monotonic() - self._renewed > self._grace:
            raise LeaseLostError(f"Lost the lease on job {self._lease.job_id}.")

    def __enter__(self) -> Heartbeat:
        self._thread.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._stop.set()
        self._thread.join(timeout=5)


class Worker:
    def __init__(self, services: Services, spark: SparkSession) -> None:
        s = services.settings
        self._services, self._spark = services, spark
        self._queue = JobQueue(services.db, s.lease_seconds, s.max_job_attempts)
        self._id = f"{socket.gethostname()}-{uuid4().hex[:6]}"
        self._started = now()
        self._current: str | None = None
        self._stop = threading.Event()
        self._next_cleanup = self._started

    def stop(self, *_: object) -> None:
        log.info("Stopping after the current job.")
        self._stop.set()

    def run(self) -> None:
        threading.Thread(target=self._announce, daemon=True).start()
        log.info("Worker %s is ready.", self._id)
        while not self._stop.is_set():
            try:
                lease = self._queue.claim(self._id)
                if lease is None:
                    self._cleanup()
            except Exception:
                log.warning("The database is unavailable; will try again.", exc_info=True)
                lease = None
            if lease is None:
                self._stop.wait(self._services.settings.poll_seconds)
            else:
                self.process(lease)

    def _announce(self) -> None:
        while not self._stop.is_set():
            try:
                values = {"seen_at": now(), "current_job": self._current}
                with self._services.db.session() as s:
                    s.execute(
                        insert(WorkerRow)
                        .values(worker_id=self._id, started_at=self._started, **values)
                        .on_conflict_do_update(index_elements=["worker_id"], set_=values)
                    )
            except Exception:
                log.warning("Could not record a heartbeat.")
            self._stop.wait(self._services.settings.heartbeat_seconds)

    def process(self, lease: Lease) -> None:
        settings = self._services.settings
        self._current = lease.job_id
        extra = {"job_id": lease.job_id, "run_id": lease.payload.get("run_id")}
        log.info("Started %s, attempt %d.", lease.kind, lease.attempts, extra=extra)
        beat = Heartbeat(
            self._queue, lease, settings.heartbeat_seconds, settings.lease_seconds * 0.8
        )
        try:
            with beat:
                try:
                    if lease.attempts > settings.max_job_attempts:
                        raise ReflowError(
                            f"Gave up after {settings.max_job_attempts} attempts; the worker kept "
                            "stopping while running this job."
                        )
                    result = self._dispatch(lease, beat)
                    self._queue.succeed(lease, result)
                    log.info("Finished %s.", lease.kind, extra=extra)
                except LeaseLostError:
                    raise
                except Exception as exc:
                    self._failed(lease, exc)
        except LeaseLostError:
            log.warning("Another worker took over %s; stopped.", lease.kind, extra=extra)
        except Exception:
            # Usually the database is down. The lease will expire and the job will be reclaimed.
            log.exception("Could not record the outcome of %s.", lease.kind, extra=extra)
        finally:
            self._current = None

    def _dispatch(self, lease: Lease, beat: Heartbeat) -> dict[str, Any]:
        match lease.kind:
            case "execute_run":
                return RunExecutor(
                    self._services, self._spark, lease, beat.check, lease.payload["run_id"]
                ).execute()
            case "build_index":
                return build_index(self._services, self._spark, lease.payload)
            case "demo":
                return DemoJobs(self._services, self._spark).run(
                    lease.payload["operation"], lease.payload["options"]
                )
        raise ReflowError(f"Unknown job kind '{lease.kind}'.")

    def _failed(self, lease: Lease, exc: Exception) -> None:
        error = describe_failure(exc)
        log.error("%s failed: %s", lease.kind, error["message"], exc_info=exc)

        def fail_run(s: Session) -> None:
            if lease.kind != "execute_run":
                return
            run = lock_run(s, lease.payload["run_id"])
            if RunState(run.state) not in TERMINAL:
                run.error = error
                set_state(s, run, RunState.FAILED, error=error["message"])

        self._queue.fail(lease, error, retryable=error["retryable"], on_final=fail_run)
        if self._spark.sparkContext._jsc.sc().isStopped():
            log.error("Spark stopped, so this process will exit and be restarted.")
            self._stop.set()

    def _cleanup(self) -> None:
        """Delete candidate branches of finished runs once their retention has passed."""
        moment: datetime = now()
        if moment < self._next_cleanup:
            return
        self._next_cleanup = moment + CLEANUP_EVERY
        cutoff = moment - timedelta(days=self._services.settings.candidate_retention_days)
        with self._services.db.session() as s:
            expired = {
                r.branch
                for r in s.scalars(
                    select(RunRow).where(
                        RunRow.finished_at < cutoff, RunRow.state.in_([t.value for t in TERMINAL])
                    )
                )
            }
        for ref in self._services.nessie.branches():
            if ref.name in expired:
                self._services.nessie.delete_branch(ref.name, ref.hash)
                log.info("Deleted expired candidate branch.", extra={"branch_name": ref.name})


def main() -> None:
    settings = get_settings()
    configure(settings.log_level)
    services = Services(settings)
    worker = Worker(services, create_session(settings))
    signal.signal(signal.SIGTERM, worker.stop)
    signal.signal(signal.SIGINT, worker.stop)
    worker.run()


if __name__ == "__main__":
    main()
