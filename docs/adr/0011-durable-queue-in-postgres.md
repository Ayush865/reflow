# ADR-0011: A leased job queue in Postgres

Status: accepted. Date: 2026-12-24.

## Context
Spark work outlives HTTP requests and must survive restarts of the API and the worker. Two workers must never both believe they own a run.

## Decision
Jobs are rows. Workers claim them with `FOR UPDATE SKIP LOCKED`, renew a 30-second lease from a separate thread, and carry a fencing number that rises with every claim. Every state change locks the job row and checks that number first, so a worker that lost its lease cannot record anything.

It can still have a Spark write in flight. That is harmless before certification, because tasks are deterministic overwrites of fixed partitions. After certification it changes the branch head, and the publish gate refuses ([ADR-0009](0009-isolation-and-publish.md)).

A job gets at most three attempts. Transient failures are retried with increasing delays, keeping finished tasks. Deterministic failures are not retried.

## Options considered
- **Celery with Redis**: another service, and its visibility timeout does not fence.
- **Running Spark in the API**: blocks requests and loses work on restart.

## Consequences and risks
A killed worker delays its run by up to 30 seconds. One worker runs one job at a time.

Enforced by `execution/queue.py`, `worker/main.py`; tests in `integration/test_queue.py`, `integration/test_runs.py` and the killed-worker test in `e2e/test_scenarios.py`.
