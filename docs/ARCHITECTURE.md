# Architecture

Reflow turns a change in one upstream table into a plan, runs the plan on an isolated catalog
branch, certifies the result against an independent recomputation, and publishes only on an explicit
action. Why it is built this way: [ADR-0002](adr/0002-not-an-orchestrator.md) (not an orchestrator),
[ADR-0009](adr/0009-isolation-and-publish.md) (branches and compare-and-swap publish),
[ADR-0011](adr/0011-durable-queue-in-postgres.md) (queue in Postgres).

## Components

| Component | Image or service | Role |
|---|---|---|
| `frontend` | `docker/frontend.Dockerfile`, nginx | Serves the web UI. Calls the API. |
| `api` | `docker/api.Dockerfile`, FastAPI on port 8400 | Plans, approvals, run control, publish, catalog reads. Runs no Spark. |
| `worker` | `docker/worker.Dockerfile`, Spark 4.1.4 | Claims jobs from Postgres, runs them, certifies. |
| `migrate` | same image as `api` | Runs `alembic upgrade head` once. |
| `postgres` | `postgres:17-alpine` | Reflow state, job queue, audit trail. Also hosts the Nessie store. |
| `nessie` | `ghcr.io/projectnessie/nessie:0.110.2` | Catalog: branches and commits. Serves Iceberg REST. |
| `minio` | built from source, `docker/minio.Dockerfile` | S3-compatible object store for Iceberg data and metadata. |
| CLI | `reflow` command in the `api` container | Uses only the public HTTP API. |

Compose file: `docker-compose.yml`. Every published port is bound to `127.0.0.1`.

## Diagram

```mermaid
flowchart LR
  browser[Browser] --> nginx[frontend nginx]
  nginx --> api[API FastAPI]
  cli[reflow CLI] --> api
  api --> pg[(Postgres)]
  api --> nessie[Nessie]
  api --> minio[(MinIO)]
  worker[Worker + Spark] --> pg
  worker --> nessie
  worker --> minio
  pg -. jobs and leases .- worker
```

Reads of Iceberg metadata from the API go through Nessie's REST endpoint and MinIO. The API never
starts Spark.

## Data flow

```mermaid
flowchart LR
  A[Change request] --> B[Plan]
  B -->|Approve, POST /runs| C[Run queued]
  C --> D[Branch reflow/run_id created at base hash]
  D --> E[Tasks: overwrite planned partitions]
  E --> F[Certify: reference, untouched, quality checks]
  F -->|all blockers pass| G[READY_TO_PUBLISH]
  F -->|blocker fails| H[FAILED]
  G -->|Publish, compare-and-swap main| I[PUBLISHED]
```

1. **Change.** `POST /changes` stores a typed change request. It is never a bare date range.
2. **Plan.** `POST /plans` computes impact at the current `main` hash. It writes no data to the
   lakehouse. Plans are immutable. See [COST_MODEL.md](COST_MODEL.md) for strategy choice.
3. **Approve.** `POST /runs` checks that `main` still equals the plan's base hash and that the
   registry fingerprint matches. It queues `execute_run`.
4. **Branch and tasks.** The worker creates `reflow/<run_id>` at the base commit and overwrites each
   task's partitions there.
5. **Certify.** The executor compares the candidate with an independent recomputation and runs the
   manifest checks. See [CORRECTNESS_CERTIFICATION.md](CORRECTNESS_CERTIFICATION.md).
6. **Publish.** `POST /runs/{id}/publish` moves `main` from the base commit to the certified commit,
   or answers 409. See [EXECUTION_AND_RECOVERY.md](EXECUTION_AND_RECOVERY.md).

Run states are listed in [EXECUTION_AND_RECOVERY.md](EXECUTION_AND_RECOVERY.md#run-states).

## Module map

All paths are under `backend/src/reflow/`.

| Module | Contents |
|---|---|
| `api/` | FastAPI routers: `catalog.py`, `planning.py`, `runs.py`, `demo.py`, `system.py`. `schemas.py` holds request bodies. `deps.py` holds shared dependencies. `app.py` wires them and maps errors. |
| `cli/main.py` | Typer CLI. Calls the HTTP API. |
| `services/` | Use cases between API or worker and the rest: `planning.py`, `runs.py`, `production.py` (what is live, interrupted publishes), `container.py` (wiring, registry sync), `index_jobs.py`, `demo_jobs.py`. |
| `domain/` | Pure logic. See the rule below. Includes `changes.py`, `planning/`, `impact/`, `estimation/`, `runs/states.py`, `index.py`, `keys.py`, `logic.py`, `errors.py`. |
| `registry/` | `manifest.py` (typed model schema), `loader.py` (reads YAML, cross-checks edges, fingerprints). |
| `catalog/` | `nessie.py` (branches, head, publish), `metadata.py` (Iceberg partition and file facts, no Spark). |
| `spark/` | `session.py` (Spark and catalogs), `context.py` (runs transforms per logic version), `recompute.py` (overwrites one task). |
| `execution/` | `executor.py` (runs and certifies a run), `queue.py` (Postgres job queue and leases). |
| `certification/` | `oracle.py` (reference recomputation and comparison), `checks.py` (pass or fail results), `certificate.py` (certificate record and Markdown). |
| `index/` | `builder.py` (Spark scans for key indexes), `service.py` (storage, lookup, freshness). |
| `worker/main.py` | Worker loop, heartbeats, failure classification, branch cleanup. |
| `persistence/` | `models.py` (SQLAlchemy tables), `db.py` (engine, sessions, `audit`). |
| `settings.py` | `REFLOW_*` environment settings. |
| `log.py` | JSON log lines with run and task context. |

Migrations are in `backend/alembic/versions/`.

## Domain has no I/O

Rule: code under `backend/src/reflow/domain/` does not read or write anything outside the process.
It has no database, HTTP, Spark, Iceberg, or file access.

Checked by reading the imports. The domain modules import the standard library, pydantic, other
domain modules, and the types `ModelSpec`, `LogicScope` and `ModelKind` from `registry/manifest.py`.
They import `Registry` from `registry/loader.py` only as a type. The loader itself does file reads and
dynamic imports, and the domain never calls it. Catalog facts arrive as arguments, for example
`analyze_impact` in `domain/planning/planner.py`. Index lookups arrive as an `IndexResolver` function.
The unit tests in `backend/tests/unit/` run without any service.

## Where the work runs

- The API does validation, planning, approval, run control, and publishing. It reads the catalog to
  compute plans. Nothing it does touches Spark.
- The worker is the only process with Spark. It runs `execute_run`, `build_index`, and `demo` jobs,
  one at a time.
- Postgres holds all durable state. A job is a row in `jobs`. See
  [DATA_MODEL.md](DATA_MODEL.md).

## Related documents

- [DATA_MODEL.md](DATA_MODEL.md): tables and constraints.
- [IMPACT_SEMANTICS.md](IMPACT_SEMANTICS.md): what affects what, with worked scenarios.
- [KEY_PARTITION_INDEX.md](KEY_PARTITION_INDEX.md): the key index.
- [COST_MODEL.md](COST_MODEL.md): strategy choice.
- [CORRECTNESS_CERTIFICATION.md](CORRECTNESS_CERTIFICATION.md): the oracle and checks.
- [EXECUTION_AND_RECOVERY.md](EXECUTION_AND_RECOVERY.md): states, leases, publish gate.
- [API.md](API.md): endpoints.
- [COMPATIBILITY.md](COMPATIBILITY.md): pinned versions.
- [TESTING.md](TESTING.md): test layers.
- ADRs: [adr/](adr/).
