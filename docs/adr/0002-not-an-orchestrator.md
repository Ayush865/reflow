# ADR-0002: Reflow is an impact-analysis engine, not an orchestrator

Status: accepted. Date: 2026-12-24.

## Context
Backfills are usually started from an orchestrator, by date range. The hard part is not running them. It is knowing which partitions are wrong, and proving that they were repaired.

## Decision
Reflow takes a *change* and returns a plan, an isolated candidate, a certificate and one gated publish. It has no scheduler, sensors, cron or general task graph. Its queue runs only its own jobs.

## Options considered
- **An Airflow or Dagster plugin**: ties the semantics to one scheduler. Nothing prevents an orchestrator from calling Reflow's API instead.
- **A general DAG runner**: a crowded field, and it would bury the feature that matters.

## Consequences and risks
Regular incremental loads stay in the user's orchestrator. While a candidate is open, any such load that commits to production makes it stale ([ADR-0009](0009-isolation-and-publish.md)).

Enforced by scope: job kinds are listed in `backend/src/reflow/worker/main.py`.
