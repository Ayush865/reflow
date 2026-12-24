# Reflow — Complete Product Requirements & Build Specification

**Product:** Reflow — Impact-Aware Backfill Planner for Lakehouses  
**Document type:** Product requirements + implementation specification for Claude Code  
**Primary user:** Data engineer / data-platform engineer operating batch lakehouse pipelines  
**Delivery target:** Fully working local-first portfolio project; no paid cloud dependency  
**Primary demo domain:** Synthetic e-commerce orders, refunds, customer revenue, and rolling metrics

---

## 1. Product vision

Reflow is a data-platform tool that answers four questions before an engineer performs a backfill:

1. **What is affected?** Which downstream models and exact partitions become incorrect when a source/model partition or transformation changes?
2. **What will it cost?** How many partitions, rows, and bytes are expected to be read and rewritten, and how long might the recomputation take?
3. **Can it be done safely?** Can the corrected data be computed in isolation, checked against production, and published without overwriting newer data?
4. **Can we prove what happened?** What was recomputed, which checks passed, what changed, and which catalog snapshot was published?

Reflow is not a generic DAG viewer, a basic ETL pipeline, or a dashboard that merely displays task status. It is an **impact analysis, selective recomputation, validation, and controlled publication system** for partitioned lakehouse data.

### One-sentence value proposition

> Given a changed model and a range of changed partitions, Reflow computes the conservative downstream blast radius, estimates the work, recomputes only the required output partitions on an isolated Iceberg/Nessie branch, validates the candidate, and publishes only when it is safe.

### Product principles

- Correctness and explainability over aggressive minimization.
- Partition-aware planning, not table-level-only dependency analysis.
- Explicit semantics over magical inference from arbitrary code.
- Branch isolation and explicit publication over in-place mutation.
- Measured estimates over invented precision.
- Local-first and free/open-source by default.
- Useful CLI/API/UI; not a screenshot-only demo.

---

## 2. Problem statement and user story

A data engineer fixes a bug in a transformation after discovering that a date partition was computed incorrectly. Re-running only that date is often insufficient:

- A trailing 30-day metric may need 30 downstream output dates refreshed.
- A monthly aggregate may need the entire corresponding month partition rebuilt.
- A global dimension or lookup change may affect every date in a dependent fact table.
- A multi-hop dependency chain may spread the impact across several layers.
- New source data may arrive while a backfill is executing.
- A failed retry must not duplicate data or publish half a result.
- An engineer must compare candidate data with the current production snapshot before publishing.

Today, engineers often calculate these ranges manually, over-recompute entire tables, or risk missing downstream partitions. Reflow makes the impact explicit and the recovery process repeatable.

### Primary user story

As a data engineer, I select a model, identify the changed input partition range, and describe the reason for the correction. Reflow shows the affected downstream models and exact partitions, explains why each was selected, estimates cost, lets me run the work in isolation, validates the candidate, and gives me a controlled publish action.

### Secondary user stories

- As a reviewer, I can inspect the full plan and its assumptions before approving a run.
- As an operator, I can see each model/partition task, logs, retries, and validation status.
- As a data-platform engineer, I can add a model and declare its partition-impact semantics without editing planner internals.
- As an engineer debugging a failure, I can resume a safe run or abandon it without damaging the production branch.
- As a technical reviewer, I can reproduce the demo and verify that a rolling-window defect propagates to the correct output dates.

---

## 3. Target users and scope

### In scope

- Single-user local deployment for a portfolio/demo environment.
- Declarative model registry and dependency graph.
- Partition-level blast-radius propagation across multiple model layers.
- Multiple explicit partition-impact rule types.
- Transparent cost/work estimation.
- Dry-run planning and approval.
- Durable backfill run state and retries.
- Spark batch recomputation into Apache Iceberg tables.
- Isolated catalog branch per backfill using Project Nessie (preferred) or a documented compatible alternative.
- Validation, old-vs-new comparison, publish gate, stale-head detection, and audit report.
- Web UI, CLI, REST API, seeded demo, tests, Docker Compose, and documentation.

### Out of scope for the core release

- General-purpose orchestration replacement for Airflow.
- Arbitrary SQL/Python static analysis that claims exact lineage without explicit contracts.
- Multi-tenant SaaS, enterprise SSO, RBAC, and production secrets management.
- Real AWS billing integration or a mandatory AWS deployment.
- Automatic publishing without approval.
- Distributed transaction guarantees across arbitrary external systems.
- Supporting every Spark SQL construct or every table format.
- Full dbt compatibility in the first release; importing a dbt manifest is an add-on.

### Explicit honesty boundary

Reflow must never claim it knows exact partition impact from arbitrary Spark code. Exact propagation is based on explicit, versioned model/edge contracts. If an edge declares unknown or unsupported semantics, use a conservative full-refresh or configured superset and show a warning. This limitation must be documented in the UI and README.

---

## 4. Product differentiators / standout features

The following are the features that make Reflow more than a basic pipeline DAG. The first five are core-release requirements; later features are prioritized add-ons.

### Core standout features

1. **Partition-level blast-radius analysis:** A date partition can fan out into different downstream date ranges depending on rolling windows, calendar buckets, joins, and global dependencies.
2. **Explainable impact paths:** For every selected output partition, show the upstream changed partition, dependency edge, rule, and calculation that caused it to be included.
3. **Conservative unknown handling:** Unsupported/unknown rules expand the impact rather than underestimating it.
4. **Cost-aware dry run:** Estimate partitions, files, bytes read/written, and compute duration from actual table metadata where available. Show assumptions and confidence.
5. **Branch-isolated recomputation:** Run Spark writes against an isolated Nessie reference so production remains unchanged while the candidate is computed.
6. **Validation before publication:** Schema checks, partition completeness, uniqueness, null constraints, business invariants, and old-vs-new metrics.
7. **Stale-main protection:** If the production catalog reference changes during a run, the candidate becomes stale and publication is blocked until re-planned/rebased safely.
8. **Durable execution state:** Persistent task state, retries, checkpoints, idempotency, failure recovery, and audit history.

### Add-on roadmap (design extension points now; implement only after core works)

| Add-on | Description | Value | Priority |
|---|---|---|---|
| A. dbt manifest import | Import `manifest.json` to seed model/dependency metadata; require explicit partition semantics where manifest lacks them | Easier adoption | P1 |
| B. SQL lineage assist | Use SQLGlot for supported SQL to suggest dependencies/partition predicates; suggestions require engineer confirmation | Less manual registry work | P1 |
| C. Airflow integration | Trigger an Airflow DAG or emit a callback/webhook; Reflow remains the planner/control plane | Fits existing batch stacks | P1 |
| D. GitHub Actions impact check | On a model change, run plan-only analysis and attach impact report to CI | Shift-left data correctness | P1 |
| E. OpenLineage ingestion | Consume run metadata and enrich model/run history | Better operational lineage | P2 |
| F. Partition-level data quality history | Track quality metrics by model/partition and identify anomalous partitions | Stronger validation | P2 |
| G. Multi-source concurrency simulator | Simulate arriving partitions during a backfill and test stale-branch behavior | Memorable demo | P1 |
| H. Scheduling optimizer | Choose execution order/concurrency based on estimated bytes and resource profile | Cost/runtime optimization | P2 |
| I. Adaptive cost model | Learn measured throughput from past runs and continuously improve estimates | More accurate planning | P2 |
| J. Exportable impact certificate | Download JSON/Markdown report with plan, assumptions, validations, snapshots, and publish hash | Auditability | P1 |
| K. Table format adapters | Add Delta/Iceberg support behind an interface; Iceberg remains the reference implementation | Extensibility | P3 |
| L. Cloud benchmark profile | Optional run against AWS S3/EMR using user-provided credentials | Real distributed benchmark | P3 |

Do not let add-ons delay a complete, tested local core. Build extension points where cheap, but avoid speculative abstraction layers.

---

## 5. Recommended architecture and technology constraints

### Local-first stack

Use these technologies unless compatibility research shows a concrete blocker. If an alternative is necessary, record an ADR with the reason and migration impact.

| Layer | Preferred technology | Why |
|---|---|---|
| API/control plane | Python 3.12+ / FastAPI / Pydantic | Strong Python ecosystem, clear REST contracts |
| Metadata DB | PostgreSQL | Durable plan/run/task state and registry |
| ORM/migrations | SQLAlchemy 2 + Alembic | Explicit relational model and migrations |
| Planner graph | NetworkX or a small typed DAG implementation | Topological traversal and cycle detection |
| Batch engine | Apache Spark / PySpark | Real distributed-style batch computation and partition writes |
| Table format | Apache Iceberg | Snapshot metadata, partitioning, incremental writes, branch workflows |
| Catalog/branching | Project Nessie | Catalog references/branches support isolated multi-table candidate state |
| Object storage | MinIO (S3-compatible) | Local S3-compatible storage without AWS account |
| Worker | Python process + durable PostgreSQL job queue | Avoid mandatory Redis/Celery infrastructure in v1 |
| Frontend | React + TypeScript + Vite | Simple, fast local UI |
| DAG visualization | React Flow (`@xyflow/react`) | Interactive dependency graph and partition highlights |
| UI styling | Tailwind CSS or equivalent open-source styling | No paid UI service |
| Charts | Recharts or equivalent | Run metrics and estimate comparisons |
| Local orchestration | Docker Compose | One-command local stack |
| Tests | pytest, integration tests, Vitest/Playwright as appropriate | Reproducible quality gates |
| CI | GitHub Actions (free-tier usage; optional) | Lint/test/build automation |

### Cost constraints

- There must be no required paid SaaS, hosted service, API key, or cloud account.
- All demo data is generated locally.
- Use Docker Compose services with open-source/free local components.
- Check image licenses and ARM64 availability. Prefer multi-architecture images.
- Optional AWS deployment must be clearly separated and never required for the happy path.
- Provide resource guidance for a laptop (default demo should run with moderate memory; document a higher-memory profile for larger data).
- Do not add Redis, Kafka, Airflow, or a second database to the core stack unless the implementation demonstrates why PostgreSQL-backed durable work queues are insufficient. These can be optional integration profiles.

### High-level service topology

```text
                 ┌─────────────────────────┐
                 │ React + TypeScript UI   │
                 │ DAG / plans / run detail│
                 └────────────┬────────────┘
                              │ REST
                 ┌────────────▼────────────┐
                 │ FastAPI control plane   │
                 │ registry / plan / approve│
                 └───────┬─────────┬───────┘
                         │         │
               metadata  │         │ durable job records
                         ▼         ▼
                 ┌────────────┐  ┌──────────────────┐
                 │ PostgreSQL │  │ Worker / executor│
                 │ plans/runs │  │ Spark submission │
                 └────────────┘  └────────┬─────────┘
                                          │ Spark + Iceberg
                              ┌───────────┴───────────┐
                              ▼                       ▼
                       ┌───────────┐           ┌─────────────┐
                       │  Nessie   │           │ MinIO / S3  │
                       │ refs/merge│           │ Iceberg data│
                       └───────────┘           └─────────────┘
```

### Worker design

- A separate worker process polls a PostgreSQL-backed queue using row locking (`FOR UPDATE SKIP LOCKED`) or an equivalent safe claim strategy.
- API requests only create jobs/state; long-running Spark work must not block HTTP request handlers.
- Worker heartbeats and lease expiry must allow recovery after a process/container restart.
- Each task/run state transition must be persisted before/after external side effects as appropriate.
- Worker must be idempotent for a given `run_id`, `task_id`, and target partition set.
- Do not implement an in-memory-only task queue.

### Spark deployment strategy

- Core demo may use Spark local mode inside the worker container to keep setup laptop-friendly, provided the job genuinely uses PySpark and writes actual Iceberg tables.
- Add an optional distributed Spark master/worker Compose profile only after local mode is stable.
- If using a Spark cluster, make driver/executor networking and MinIO/Nessie connectivity explicit.
- Use Iceberg's supported Spark write APIs; do not manually edit Iceberg metadata files.

### Branch/catalog strategy

Prefer Nessie-backed catalog branching so a single backfill can stage a consistent multi-table catalog state. Verify the exact Spark/Iceberg/Nessie compatibility matrix and branch semantics before implementation. The app must create a branch from a recorded base reference/hash, configure the Spark job to write against that branch, validate its results, and merge/publish only when the production reference has not changed unexpectedly.

Native per-table Iceberg branches may be used only if the implementation can prove that multi-table publish semantics are safe for this product. If not, keep Nessie as the catalog-level branch mechanism.

---

## 6. Demo data domain and end-to-end scenario

Use a synthetic e-commerce domain because it creates realistic dependencies and nontrivial partition impact without external data.

### Tables / models

At minimum, create these Iceberg tables:

1. `bronze.orders_raw` — raw order events, partitioned by `event_date`.
2. `silver.orders_clean` — deduplicated/normalized order facts, partitioned by `business_date`.
3. `gold.daily_customer_revenue` — daily revenue by customer and region, partitioned by `metric_date`.
4. `gold.customer_revenue_30d` — trailing 30-day revenue by customer, partitioned by `metric_date`.
5. `gold.monthly_region_revenue` — monthly regional revenue, partitioned by `month_start`.
6. `gold.daily_region_kpis` — daily order count/revenue/refund metrics, partitioned by `metric_date`.

If six models make v1 too large, the minimal acceptance graph is four models: raw → clean → daily aggregate → rolling 30-day aggregate. The monthly rollup and regional KPI models demonstrate more impact policies and should be included if practical.

### Synthetic data generator

Generate deterministic records with a fixed seed. Include:

- `order_id`, `customer_id`, `region`, `event_ts`, `event_date`, `business_date`, `order_amount`, `status`, `event_type`, `updated_at`, `source_event_id`.
- Multiple events per order (created, paid, refunded, cancelled) and deliberate duplicate event IDs.
- A small configurable late-arriving event percentage.
- A configurable number of dates, customers, orders, and regions.
- At least one intentionally injected transformation defect for the guided demo (e.g. one historical date's refund handling is wrong).
- A deterministic `seed` option so two demo runs can be compared.

Default demo volume should be laptop friendly (e.g. 100k–500k event rows, configurable); add a `--scale` option for larger benchmark runs. The README must label generated scale and environment, not claim benchmark figures without running them.

### Canonical guided scenario

Demonstrate a bug fix to a `silver.orders_clean` partition on date `D`:

- `silver.orders_clean` has a same-date dependency from `bronze.orders_raw`.
- `gold.daily_customer_revenue` depends on the same business date.
- `gold.customer_revenue_30d` computes a trailing 30-calendar-day metric. If input day `D` changes, output metric dates `D` through `D + 29 days` must be selected (for a trailing window where output date `T` reads input dates `[T-29, T]`).
- `gold.monthly_region_revenue` maps an input date to the containing month partition.
- The plan preview must explain these calculations.
- Run the backfill and verify target results against a full-recompute reference for the affected output partitions.

A second guided scenario should demonstrate conservative full refresh when a dependency's impact policy is `unknown` or `all_partitions`.

---

## 7. Model registry and manifest contract

Models are registered from YAML files under `config/models/` (or another clearly documented directory). Postgres stores the loaded registry version and run-specific metadata. The manifest must be versioned and validated on startup/registration.

### Required model fields

- `model_id`: stable unique ID, e.g. `silver.orders_clean`.
- `description`.
- `layer`: bronze/silver/gold (free-form allowed).
- `owner` (optional string; demo can use `data-platform`).
- `code_entrypoint`: importable Python module/function or safe registered transform ID; no arbitrary user-supplied shell command from API.
- `output_table`: fully qualified Iceberg identifier.
- `partition_column`: output partition column.
- `partition_type`: date/month/string/integer as supported.
- `dependencies`: list of upstream model IDs with edge-level impact contracts.
- `validation`: list of checks/thresholds.
- `enabled` and `version`.

### Edge-level partition impact policy types

Implement at least the following deterministic rule types:

1. `same_partition`: input partition value maps to the same output partition value.
2. `trailing_window`: an input partition `D` affects output dates `D` through `D + (window_days - 1)` for a trailing window where output date `T` reads inputs `[T-(window_days-1), T]`.
3. `leading_window` or generalized `lookback_lookahead`: configurable offsets that expand the output interval safely.
4. `calendar_bucket`: input daily date maps to containing output month (or another declared bucket supported by v1).
5. `all_partitions`: any upstream change affects every known output partition.
6. `unknown`: conservative fallback to all known output partitions and a visible warning.
7. Optional `no_data_impact`: metadata-only dependency; must be explicit and used sparingly.

Every rule must have a pure function and unit tests. Support unioning multiple affected input intervals. Detect invalid values, invalid dates, unsupported calendar rules, and cycles.

### Example manifest (illustrative; Claude must refine into a validated schema)

```yaml
version: 1
models:
  - model_id: silver.orders_clean
    description: Deduplicated and normalized order events.
    layer: silver
    code_entrypoint: reflow_demo.transforms.orders_clean:run
    output_table: lakehouse.silver.orders_clean
    partition_column: business_date
    partition_type: date
    dependencies:
      - model_id: bronze.orders_raw
        impact:
          type: same_partition
          input_partition_column: event_date
          output_partition_column: business_date
    validation:
      - type: not_null
        columns: [order_id, customer_id, business_date]
      - type: unique
        columns: [order_id, source_event_id]

  - model_id: gold.customer_revenue_30d
    description: Trailing 30-day revenue by customer.
    layer: gold
    code_entrypoint: reflow_demo.transforms.customer_revenue_30d:run
    output_table: lakehouse.gold.customer_revenue_30d
    partition_column: metric_date
    partition_type: date
    dependencies:
      - model_id: gold.daily_customer_revenue
        impact:
          type: trailing_window
          window_days: 30
          input_partition_column: metric_date
          output_partition_column: metric_date
```

Do not copy the illustrative schema blindly if a cleaner typed schema is warranted; document the final schema and supply valid sample manifests.

### Registry requirements

- Load/validate manifests at startup and expose model CRUD/read endpoints (write APIs may be admin-only/local-only).
- Reject duplicate IDs, missing dependencies, cycles, invalid rule config, and unsafe entrypoints.
- Build a DAG and topological order.
- Preserve manifest version/fingerprint in every plan/run so later registry changes cannot silently alter an existing plan.
- Show model descriptions, layer, partition column, upstream/downstream relationships, and rule type in the UI.

---

## 8. Blast-radius planning engine

This is the core domain logic. Keep it framework-independent and heavily unit-tested.

### Inputs

- changed model ID;
- changed partition start/end (or explicit partition list for a future extension);
- reason/change ticket text;
- selected planning mode (normal / conservative full refresh);
- current catalog reference/hash and model registry fingerprint;
- optional user-provided change classification.

### Outputs

- ordered list of affected models;
- exact output partition sets/ranges for every model;
- dependency paths explaining inclusion;
- rule evaluation traces;
- unknown/unsupported-rule warnings;
- full-refresh flags;
- read partitions required for calculation (may exceed write partitions for windowed transforms);
- estimated work statistics where known.

### Propagation algorithm

1. Validate the root model and partition range.
2. Traverse the dependency graph in topological order downstream from the changed node.
3. For each edge from affected upstream model `U` to downstream model `D`, apply the edge's declared impact rule to the affected partitions of `U`.
4. Union results from multiple upstream dependencies.
5. If multiple paths reach the same downstream model, union and normalize ranges; retain every explanation path or a compact set of representative paths.
6. Determine downstream read partitions separately from output write partitions. A rolling 30-day model writing output dates `D..D+29` may need input dates from `D-29..D+29` to compute its outputs; document and test the exact interval math.
7. If a policy is unknown, unsupported, malformed, or cannot be evaluated safely, conservatively select all known partitions for that downstream table and emit a warning. Never silently use an empty impact.
8. Detect and reject cycles before planning.
9. Return a deterministic plan fingerprint from all inputs, manifests, rules, and resolved partition sets.

### Required edge-rule tests

- Same partition `2026-12-01` → `2026-12-01`.
- Trailing 30-day window: changed input `2026-12-01` affects metric dates `2026-12-01` through `2026-12-30` inclusive.
- Two changed input days produce a merged/normalized union of output intervals.
- Daily-to-monthly mapping selects only the containing month(s).
- `all_partitions` selects every known output partition.
- `unknown` also selects all known output partitions and adds a warning.
- Multiple upstream paths union correctly.
- A downstream window's read range is larger than its output/write range where required.
- Empty or inverted ranges are rejected.
- Leap day, month/year boundaries, and date inclusivity are tested.
- Cyclic model graph is rejected with a useful diagnostic.

### Plan explanation UX

Each affected model should show:

- why it is affected;
- upstream model and source partition(s);
- rule type and rule parameters;
- calculated output partitions;
- required input partitions;
- whether the impact is exact-under-contract or conservative;
- any assumption/warning.

---

## 9. Cost and workload estimator

The estimator must be honest and auditable. It must not promise precise wall-clock cost on a laptop.

### Statistics sources (priority order)

1. Iceberg metadata tables/files metadata queried through Spark to get file sizes, record counts, partition values, and snapshot information where supported.
2. A stats registry populated from measured prior executions.
3. Synthetic demo statistics with explicit `synthetic` provenance.
4. Unknown when no evidence exists.

Implement a `TableStatsProvider` interface so Iceberg metadata details are not coupled to the planner.

### Estimate fields

For each affected model and the entire plan, expose:

- number of target write partitions;
- number of required read partitions;
- files expected to be read/written where known;
- estimated bytes read;
- estimated bytes written;
- estimated rows processed where known;
- estimated duration from configurable observed throughput/resource profile;
- confidence/provenance (`measured`, `metadata-derived`, `synthetic`, `unknown`);
- reasons why estimates may be low-confidence.

### Cost formula

A transparent configurable formula is acceptable, for example:

`estimated_seconds = estimated_bytes_read / configured_read_throughput_bytes_per_second + estimated_bytes_written / configured_write_throughput_bytes_per_second + fixed_overhead_seconds`

If a cloud-like cost profile is enabled, calculate cost from a user-configured hourly rate; do not hard-code a claim that the local run has a real AWS price. Keep compute cost and object-store rewrite bytes distinct.

### Estimate validation

After execution, store actual rows/files/bytes/duration when measurable. Compare actual versus predicted and display estimation error. Do not auto-train a complicated model in v1.

---

## 10. Backfill execution engine

### Run lifecycle

Persist explicit state transitions. Suggested states:

`CREATED → PLANNED → APPROVED → QUEUED → RUNNING → VALIDATING → READY_TO_PUBLISH → PUBLISHED`

Terminal/exception states: `FAILED`, `CANCELLED`, `STALE`, `REJECTED`.

Transitions must be validated. A run cannot skip validation or publish from `FAILED`, `STALE`, or `CANCELLED`.

### Execution flow

1. User requests a plan; no data writes occur.
2. Persist plan inputs, expanded partitions, registry fingerprint, and base production catalog hash/reference.
3. User approves execution.
4. Worker claims the run using a durable DB lease.
5. Create a unique isolated Nessie branch/reference from the recorded base hash.
6. Start Spark with the branch-specific catalog configuration.
7. Execute affected models in topological order, passing exact output/write partitions and the required upstream/read range.
8. Each model writes only its selected output partitions to the candidate branch. Use deterministic overwrite/merge semantics for the target partitions; never append blindly on retry.
9. Persist a checkpoint after each completed model/partition task.
10. Run validation against candidate branch data.
11. Compare candidate metrics/data against the current main reference.
12. Mark `READY_TO_PUBLISH` only when all mandatory checks pass and main has not moved from the recorded base.
13. User explicitly selects Publish.
14. Before publish, re-read current main hash. If it differs from the recorded base hash, mark `STALE` and block publication; offer a re-plan/re-execute workflow. Do not blindly merge over concurrent commits.
15. Publish/merge candidate reference using the catalog's supported atomic operation. Record resulting main hash/snapshot.
16. Produce an audit/impact certificate.
17. Retain or expire the candidate branch according to a configurable retention period; never immediately delete evidence needed for audit/debugging.

### Idempotency and retries

- API supports an idempotency key for plan/run creation.
- A deterministic run fingerprint prevents accidental duplicate publication of the same request against the same base hash and registry version.
- Retries must check task checkpoints and avoid adding duplicate records.
- If a Spark task finishes but the worker crashes before saving state, a retry must safely detect/reapply the deterministic partition overwrite.
- Lease expiry and heartbeat recovery must be tested.
- Cancellation is cooperative at safe task boundaries; do not kill a Spark process in a way that corrupts production.

### Branch safety

- The production/main catalog reference is read-only during planning and candidate compute.
- Use supported Iceberg/Nessie APIs and Spark catalog options. No direct file deletion or manual metadata editing.
- Candidate branches must be isolated and named with a sanitized run identifier.
- Record branch base hash and candidate commit hash.
- A branch created from an old base must never publish after main moves without a safe rebase/re-run.
- Test concurrent main-branch update during candidate execution and verify publish is blocked.

### Error handling

- Distinguish planning, infrastructure, Spark job, validation, stale-head, and publication errors.
- Persist concise user-facing error and detailed structured logs.
- Retry only retryable failures (transient connection, worker interruption, Spark executor loss); validation failure requires correction or explicit plan update.
- Failed runs keep their audit trail and candidate reference for diagnosis until cleanup policy permits removal.

---

## 11. Validation and comparison framework

Validation runs on the candidate branch before publication.

### Built-in checks

- Schema compatibility against registered expected schema or previous production schema.
- Required columns and non-null constraints.
- Uniqueness of declared business keys.
- Partition completeness: every expected target partition exists and has data or an explicitly allowed empty result.
- Row-count thresholds / sudden-drop checks, configurable per model.
- Business invariants for demo data (e.g. paid-order amount and refunded amount are non-negative; net revenue equals gross paid minus refunds under the demo definition).
- Duplicate event/business key detection.
- Referential checks where declared.
- Old-vs-new aggregate comparison for selected metrics: count, sum, min/max, distinct keys where practical.
- Optional sampled row-level diff for the demo; mark sampling clearly.

### Gate semantics

- Each check has severity: `BLOCKER`, `WARNING`, or `INFO`.
- Any `BLOCKER` failure prevents `READY_TO_PUBLISH`.
- Warnings are visible and must be acknowledged; allow policy configuration to make them blocking.
- Validation output includes SQL or expression/parameters where practical, measured values, expected threshold, and pass/fail.
- Do not silently suppress check failures.

### Difference report

For each target model/partition show before/after:

- row count;
- key count or distinct entity count where available;
- selected business aggregates (revenue, refunds, order count);
- changed metrics / percentage deltas;
- validation results.

This is not a general-purpose row-level diff engine; the objective is an auditable, useful pre-publication review.

---

## 12. API requirements

Use versioned REST routes under `/api/v1`. Exact payload naming can be refined, but all capability below must exist and be documented in OpenAPI.

### Health and system

- `GET /health/live`
- `GET /health/ready` — validates Postgres and relevant catalog/object-store connectivity.
- `GET /api/v1/system/info` — app version, compatibility matrix, demo mode, feature capabilities.

### Models and lineage

- `GET /api/v1/models`
- `GET /api/v1/models/{model_id}`
- `GET /api/v1/lineage` — nodes and edges for the DAG.
- `GET /api/v1/lineage/impact-preview?model_id=...&start=...&end=...` — optional quick read-only plan.
- `POST /api/v1/models/reload` — reload validated manifest (local/demo only or protected).

### Plans

- `POST /api/v1/plans` — create dry-run plan.
- `GET /api/v1/plans/{plan_id}`
- `GET /api/v1/plans/{plan_id}/explanations`
- `GET /api/v1/plans/{plan_id}/estimate`

### Runs

- `POST /api/v1/runs` — create/approve queue request referencing a plan; do not publish.
- `GET /api/v1/runs`
- `GET /api/v1/runs/{run_id}`
- `GET /api/v1/runs/{run_id}/tasks`
- `GET /api/v1/runs/{run_id}/logs`
- `POST /api/v1/runs/{run_id}/cancel`
- `POST /api/v1/runs/{run_id}/retry` — only eligible failed tasks/run.
- `POST /api/v1/runs/{run_id}/publish` — explicit gated publish.
- `POST /api/v1/runs/{run_id}/replan` — new base after stale head; must create a new plan or immutable plan version.

### Data and audit

- `GET /api/v1/tables/{table_id}/partitions`
- `GET /api/v1/runs/{run_id}/validations`
- `GET /api/v1/runs/{run_id}/diff`
- `GET /api/v1/runs/{run_id}/certificate` — JSON and/or downloadable Markdown.

Use consistent error bodies, pagination for history, explicit validation errors, and proper status codes. API docs must contain sample requests/responses and state diagrams.

---

## 13. Web UI requirements

Build a functional and polished interface; no inert buttons or static fake data in the primary workflow.

### Navigation

- Overview
- Lineage
- New backfill plan
- Runs / history
- Tables / partitions
- Settings / system info

### Overview page

Show:

- total registered models and tables;
- recent backfill runs by state;
- recent actual runtime and bytes rewritten where available;
- last successful publication;
- link to the guided demo.

Use real API data, with a useful empty state before seeding.

### Lineage page

- Interactive DAG with model nodes grouped/labeled by layer.
- Click node to view metadata, dependencies, partition column, and edge impact policies.
- On a plan, highlight affected nodes and show affected output partition ranges.
- Show dependency edge labels (same partition, trailing 30-day, month bucket, all partitions, unknown).
- Support zoom, pan, fit-to-view, and an accessible textual lineage alternative.

### New plan page

Form fields:

- changed model;
- partition start and end (date picker for date-partitioned models);
- reason/change description;
- optional planning mode (normal/conservative).

On submit, call the plan API and show:

- plan summary;
- affected model count;
- target partition count;
- required read partition count;
- estimated bytes/duration with provenance/confidence;
- warnings;
- affected DAG and per-model partition details;
- explanation for why each downstream model/partition is included.

### Run detail page

Show:

- state and timeline;
- base hash, branch name, candidate hash;
- task list by model/partition;
- real worker logs with structured fields;
- retry/cancel controls only when valid;
- validation checklist and actual-vs-estimated stats;
- old-vs-new aggregate diff;
- clear blocked reason if stale or failed.

### Publish gate

- Publish button is disabled unless state is `READY_TO_PUBLISH` and all blockers pass.
- Show a confirmation modal summarizing models/partitions and validation.
- Recheck server-side before publish; client state is not trusted.
- Show resulting main hash/snapshot after successful publish.

### UX standards

- Responsive on desktop and tablet; readable on small screens.
- Keyboard accessible; visible focus; semantic labels.
- Loading, empty, error, stale, failed, and success states.
- Consistent formatting for dates, bytes, durations, and numbers.
- Never use decorative sample values where the backend has no real value.

---

## 14. CLI and developer workflows

Provide a simple CLI (Typer or equivalent) that wraps core API/domain operations or uses the same application services.

Minimum commands (exact names can be refined):

```bash
reflow system check
reflow demo seed --days 60 --orders 100000 --seed 42
reflow models validate
reflow models list
reflow plan create --model silver.orders_clean --start 2026-11-10 --end 2026-11-10 --reason "Fix refund status mapping"
reflow plan show <plan-id>
reflow run start <plan-id>
reflow run status <run-id>
reflow run validate <run-id>
reflow run publish <run-id>   # explicit command; performs server-side gate checks
reflow demo reset             # destructive; must warn and require an explicit flag
```

Document UI and CLI usage. The CLI must not offer a bypass that publishes a run failing server-side gates.

---

## 15. Persistence model (logical requirements)

Use PostgreSQL with Alembic migrations. The exact schema may vary, but entities must support:

- `model_registry`: model metadata, manifest version/fingerprint, config JSON, enabled status.
- `model_dependency`: upstream/downstream edge and impact rule JSON.
- `plans`: immutable input request, expanded impact graph, rule trace, estimate, registry fingerprint, base catalog hash, plan fingerprint, creator, timestamps.
- `plan_partitions`: affected/read/write partition ranges per model.
- `runs`: plan reference, state, idempotency key, run fingerprint, branch, base/candidate/published hashes, timestamps, error summary.
- `run_tasks`: model/partition task, state, attempt, lease/heartbeat, checkpoint, metrics, logs reference.
- `validation_results`: check ID/type/severity/status, measured/expected values, details.
- `run_metrics`: actual bytes/rows/files/duration and estimate comparison.
- `audit_events`: immutable append-only event history for plan, approve, execute, validate, publish, cancel, retry, and stale transitions.

Use JSONB only for naturally variable rule traces/configs; keep query-critical identifiers, state, timestamps, and partition bounds in typed columns. Add indexes for state, created time, model ID, run ID, and idempotency lookup.

---

## 16. Non-functional requirements

### Reliability

- API restart must not lose plans or run states.
- Worker restart must recover expired leases and resume/retry safely.
- Duplicate API requests with the same idempotency key must not launch duplicate work.
- A failed candidate must never mutate the main branch.
- Publish must be blocked on stale main/catalog state or failed mandatory checks.

### Performance

- Planner should operate on model graph/partition ranges without scanning raw data.
- Avoid expanding huge date ranges into millions of individual values when interval algebra is sufficient.
- Use range normalization and bounded previews; paginate long partition lists.
- UI graph and plan view should remain usable for at least 100 models in the demo/test fixture.
- Benchmark performance with stated local hardware and dataset size; do not present unmeasured claims.

### Security / safety

- Local demo binds to localhost by default; explain if exposing ports on a network.
- No arbitrary code execution through the API. Model entrypoints are allow-listed in repository configuration.
- No secrets committed. Default local credentials are clearly marked development-only.
- Sanitize branch names, paths, and user-provided reason text.
- Avoid logging full sensitive data rows; log IDs/counts/metadata only.
- Destructive reset/cleanup commands require explicit confirmation/flag.

### Maintainability

- Clear separation: domain planner, registry, estimation, execution, catalog adapters, API, UI.
- Typed interfaces for table stats, catalog references, Spark execution, and validation checks.
- Avoid overengineering generic plugin frameworks; provide only the extension points needed by the product.
- Keep dependencies pinned/locked and document update process.

---

## 17. Testing strategy and mandatory scenarios

### Unit tests

- manifest validation and version/fingerprint calculation;
- DAG construction, cycle detection, and topological order;
- every impact policy and range-union behavior;
- window math (including month/year boundaries and leap years);
- unknown-rule conservative fallback;
- explainability path generation;
- run state transition rules;
- idempotency and deterministic fingerprint logic;
- estimator formulas and provenance;
- validation threshold behavior.

### Integration tests

Use disposable Docker Compose dependencies or test fixtures:

- Postgres migration/bootstrap;
- MinIO bucket creation and object write/read;
- Nessie branch create/list/hash operations;
- Spark writes/reads Iceberg tables;
- candidate branch does not change main before publish;
- candidate branch can be published through supported catalog operations;
- restart worker mid-run and recover;
- rerun a task without duplicate rows;
- stale main-head blocks publish;
- validation failure blocks publish.

### End-to-end acceptance tests

1. Start clean stack and seed deterministic demo.
2. Open lineage and verify the expected model graph.
3. Create plan for one day in `silver.orders_clean`.
4. Assert `gold.daily_customer_revenue` receives the same day.
5. Assert `gold.customer_revenue_30d` receives exactly the 30 output dates dictated by the documented trailing-window definition.
6. Assert monthly aggregate receives the containing month partition.
7. Verify estimate provenance and all assumptions are visible.
8. Execute the plan; assert a candidate branch is created and main hash remains unchanged.
9. Assert Spark writes only planned output partitions and required reads include window lookback.
10. Run validations; deliberately inject a failing invariant in one test and prove publish is blocked.
11. Complete a passing run and verify explicit publish changes the main reference.
12. Simulate a concurrent main commit after candidate execution and prove publish is blocked as `STALE`.
13. Retry an interrupted task and prove data is not duplicated.
14. Export and inspect an impact certificate.

### Full-recompute oracle

For the demo transformation, implement a test-only full recomputation reference. Compare the selective backfill output for affected partitions against the output of a full rebuild. This is a key correctness proof: the planner must select a sufficient set of output partitions, and selective computation must match the full recompute for those partitions.

### Quality gates

- Python formatter/linter and type checks.
- Frontend formatter/linter and TypeScript checks.
- All unit tests pass.
- Integration tests pass in documented environment.
- Frontend production build succeeds.
- Compose health checks succeed.
- README quickstart tested from a clean checkout.

---

## 18. Observability and auditability

- Structured JSON application logs.
- Include `plan_id`, `run_id`, `task_id`, `model_id`, `branch`, `attempt` in applicable logs.
- Persist state transition audit events.
- Expose worker heartbeat and queue depth on readiness/system info.
- Add basic Prometheus metrics only if easy and local; not a blocker for core.
- Show estimated-vs-actual bytes and runtime.
- Generate an impact certificate containing request, plan fingerprint, manifest version, affected model/partition map, explanation traces, estimates/provenance, base catalog hash, validation results, candidate hash, publish result, and timestamps.

---

## 19. Repository structure to create

Claude Code must create and maintain a clean repo similar to the following (adjust where sensible, but document deviations):

```text
.
├── CLAUDE.md                         # concise always-loaded project instructions
├── AGENTS.md                         # agent roles, ownership, delegation, review policy
├── README.md
├── PROJECT_BUILD_SPEC.md             # this source specification; retain in repo
├── .env.example
├── .gitignore
├── Makefile
├── docker-compose.yml
├── docker/
│   ├── api.Dockerfile
│   ├── worker.Dockerfile
│   └── frontend.Dockerfile
├── config/
│   ├── models/
│   ├── validation/
│   └── resource-profiles/
├── backend/
│   ├── pyproject.toml
│   ├── alembic.ini
│   ├── alembic/
│   ├── src/reflow/
│   │   ├── api/
│   │   ├── cli/
│   │   ├── domain/
│   │   │   ├── graph/
│   │   │   ├── impact/
│   │   │   ├── planning/
│   │   │   ├── estimation/
│   │   │   └── runs/
│   │   ├── registry/
│   │   ├── persistence/
│   │   ├── catalog/
│   │   ├── execution/
│   │   ├── spark/
│   │   ├── validation/
│   │   ├── audit/
│   │   └── settings.py
│   └── tests/
│       ├── unit/
│       ├── integration/
│       └── e2e/
├── demo/
│   ├── data_generator/
│   ├── transforms/
│   ├── scenarios/
│   └── expected_results/
├── frontend/
│   ├── package.json
│   ├── src/
│   │   ├── app/
│   │   ├── components/
│   │   ├── features/
│   │   ├── lib/
│   │   └── pages/
│   └── tests/
├── scripts/
├── docs/
│   ├── PRD.md
│   ├── ARCHITECTURE.md
│   ├── DECISIONS.md
│   ├── COMPATIBILITY.md
│   ├── IMPLEMENTATION_PLAN.md
│   ├── API.md
│   ├── DATA_MODEL.md
│   ├── PARTITION_IMPACT_RULES.md
│   ├── EXECUTION_AND_RECOVERY.md
│   ├── TESTING.md
│   ├── DEMO_RUNBOOK.md
│   ├── SECURITY.md
│   ├── ADD_ON_ROADMAP.md
│   └── adr/
│       ├── ADR-0001-version-matrix.md
│       ├── ADR-0002-catalog-branching.md
│       ├── ADR-0003-partition-impact-contracts.md
│       ├── ADR-0004-durable-worker-queue.md
│       └── ADR-0005-local-first-stack.md
└── .claude/
    ├── agents/
    │   ├── repo-scout.md
    │   ├── docs-maintainer.md
    │   ├── implementation-engineer.md
    │   ├── spark-iceberg-engineer.md
    │   ├── quality-engineer.md
    │   ├── architecture-risk-reviewer.md
    │   └── lakehouse-correctness-reviewer.md
    ├── rules/
    │   ├── python.md
    │   ├── frontend.md
    │   └── data-platform.md
    └── skills/
        ├── verify-local-stack/SKILL.md
        ├── add-model/SKILL.md
        └── run-backfill-demo/SKILL.md
```

The project may use a more compact structure if the modules remain clear. Do not create empty documentation files and call the phase complete; each required doc must contain useful, project-specific information.

---

## 20. Documentation and agent artifacts Claude must generate

Before substantial coding, generate these documents from this spec and keep them synchronized:

### `AGENTS.md`

Define:

- lead agent responsibilities;
- Haiku / Sonnet / Opus routing policy;
- agent ownership boundaries;
- when to delegate vs keep work in main context;
- code review and handoff expectations;
- no parallel edits to the same files unless coordinated;
- which work requires Opus review;
- test evidence required before declaring done.

### `docs/PRD.md`

A cleaned-up product-facing PRD with goals, non-goals, personas, flows, requirements, acceptance criteria, roadmap, risks, and success metrics. Preserve the correctness boundaries in this spec.

### `docs/ARCHITECTURE.md`

Show component diagram, request/job flows, data flow, catalog branch flow, deployment topology, module ownership, trust boundaries, failure/recovery paths, and the tested version matrix. Include Mermaid diagrams where helpful.

### `docs/DECISIONS.md` and ADRs

`DECISIONS.md` is an index of accepted/rejected decisions. Create the five baseline ADRs listed above and add more for consequential changes. Each ADR includes context, decision, alternatives, trade-offs, status, and date.

### `docs/COMPATIBILITY.md`

Record exact tested versions and official source links for Python, Java, Spark, Scala binary version, Iceberg Spark runtime, Nessie server/integration, MinIO image, Postgres, Node, and frontend tooling. Also record the command/evidence used to verify the combination. The build must fail early with a helpful message if the configured version matrix is internally inconsistent.

### `docs/PARTITION_IMPACT_RULES.md`

Explain formulas, inclusive/exclusive boundaries, date semantics, input-read versus output-write partitions, conservative unknown behavior, and worked examples. This is a correctness-critical document.

### `docs/EXECUTION_AND_RECOVERY.md`

State machine, worker lease/checkpoint flow, retry/idempotency behavior, branch lifecycle, stale-head protection, validation gates, publish semantics, and cleanup/retention policy.

### Other docs

Create implementation plan, API reference, data model, testing strategy, security notes, add-on roadmap, local demo runbook, and quick troubleshooting guide. The README should link to these docs.

---

## 21. Claude Code build phases and delivery plan

Work in phases. Each phase must end with a short report containing files changed, commands run, test results, open risks, and next phase.

### Phase 0 — Reconnaissance, docs, and decisions

- Inspect repository and environment.
- Read this full spec.
- Verify upstream compatibility using official documentation.
- Create all required docs and agent definitions.
- Produce a phased implementation checklist.
- Record architecture decisions before coding.
- Do not spend Opus on routine doc scaffolding; use Haiku for bounded doc tasks, Sonnet medium for normal architecture synthesis, and Opus only for disputed high-risk branch/publication semantics.

**Exit criteria:** Version matrix and architecture decisions documented; all expected doc/agent files exist and contain useful content.

### Phase 1 — Local infrastructure and skeleton

- Compose Postgres, MinIO, Nessie, API, worker, frontend.
- Health checks, migrations, local bucket/bootstrap, structured logging.
- `.env.example`, Makefile, one-command startup.
- Confirm ARM64-compatible local stack.

**Exit criteria:** Clean stack starts and reports ready; no app-level feature mocked.

### Phase 2 — Registry and demo lakehouse

- Typed model manifest schema and validation.
- DAG build, topological sort, cycle rejection.
- Synthetic data generator.
- Spark/Iceberg table creation and deterministic sample transforms.
- Nessie main branch/reference and basic catalog read/write test.

**Exit criteria:** Seed command writes real data to real Iceberg tables in MinIO; model graph appears through API.

### Phase 3 — Impact planner

- Implement and unit-test all required partition impact rules.
- Separate output write partitions from required read partitions.
- Explanation traces and unknown fallback.
- Plan persistence and deterministic fingerprints.

**Exit criteria:** Mandatory rule tests pass, including exact 30-day forward impact for a trailing 30-day metric.

### Phase 4 — Estimation

- Iceberg/table stats provider.
- Registry/metadata fallback with provenance.
- Runtime/bytes estimate and uncertainty display.
- Actual-vs-estimated metrics schema.

**Exit criteria:** Plan shows estimates or clearly says unknown; no hard-coded fake values.

### Phase 5 — Backfill execution and catalog branching

- Durable PostgreSQL worker queue/leases.
- Nessie branch creation from captured base hash.
- Spark branch-specific writes and partition-targeted transforms.
- Checkpoints, retries, cancellation boundaries, failure states.
- Stale main hash detection.

**Exit criteria:** End-to-end backfill writes to candidate branch while main stays unchanged; worker restart/retry is safe.

### Phase 6 — Validation and publish gate

- Built-in validation checks.
- Candidate-vs-main metric diff.
- Explicit publish endpoint and UI confirmation.
- Safe merge/publish and resulting hash tracking.
- Certificate export.

**Exit criteria:** Passing run can publish; failed validation and stale main both block publication.

### Phase 7 — UI and CLI completeness

- Overview, lineage, plan, run history/detail, validation, publish gate, system info.
- CLI wrappers and destructive-action protection.
- No inert buttons.

**Exit criteria:** A developer can complete the whole guided workflow from UI and CLI.

### Phase 8 — Hardening, docs, and final demo

- Full integration/e2e tests.
- Concurrency/stale branch scenario.
- Failure/retry scenario.
- Security and accessibility review.
- CI, clean-install test, screenshots/GIF optional (do not let visuals replace executable proof).
- Record actual benchmark environment/results, no fabricated claims.

**Exit criteria:** Definition of done in root `CLAUDE.md` is met.

---

## 22. Required demo script / README quickstart

The final README must present a working path equivalent to:

```bash
# 1. Clone/open repository and configure local environment
cp .env.example .env

# 2. Start local services
make up
make health

# 3. Initialize schema and load deterministic demo data
make migrate
make demo-seed

# 4. Inspect registered models and lineage
make models
make lineage

# 5. Create a dry-run plan for one historical day
make demo-plan

# 6. Execute candidate backfill
make demo-run

# 7. Inspect validation and before/after differences
make demo-validate

# 8. Explicitly publish only after the gate passes
make demo-publish

# 9. Verify the main reference/snapshot and download certificate
make verify-published
make demo-certificate
```

If commands differ, update README, Makefile, CLI help, and demo runbook consistently. Include exact UI URL and API docs URL. Include teardown/reset commands and warn about data deletion.

### Final guided demo narrative

The README must explain:

1. The demo generator produced `N` records over `D` days (values must come from the actual run).
2. A historical order/refund transformation has a deliberate bug.
3. The engineer plans a correction for one `silver.orders_clean` date.
4. Reflow propagates the impact to same-day revenue, 30-day rolling revenue, and monthly rollup partitions.
5. The estimate explains the number of partitions and metadata-derived/synthetic provenance.
6. Spark recomputes on a candidate branch.
7. Validation compares the candidate with defined business invariants and a full-recompute test oracle.
8. Publication is explicit and blocked if main changes concurrently.
9. A final certificate proves which partitions and hashes were involved.

---

## 23. Success metrics for the project itself

Measure these in the demo/benchmark harness:

- **Planner correctness:** 100% of mandatory rule fixtures match expected affected partition sets.
- **Selective recompute correctness:** candidate results match full-recompute oracle for every selected output partition.
- **No accidental production writes:** main reference unchanged through plan, execution, and validation.
- **Safe publish:** explicit passing run updates main; failed/stale run cannot publish.
- **Idempotency:** retries do not create duplicate records or duplicate publication.
- **Estimate transparency:** every estimate has provenance and assumptions; unknowns are displayed.
- **Reproducibility:** one-command local setup and deterministic seed scenario.

Do not state numerical speedups, savings, scale, or accuracy in marketing copy until measured with a documented dataset and environment.

---

## 24. Risks and mitigations

| Risk | Mitigation |
|---|---|
| Spark/Iceberg/Nessie version mismatch | Verify official compatibility, pin exact matrix, integration-test at startup/CI |
| Incorrect partition propagation | Explicit contracts, conservative unknown fallback, full-recompute oracle, exhaustive interval tests |
| Read range mistaken for write range | Model them separately; rolling-window tests prove lookback semantics |
| Branch publish overwrites newer data | Capture base hash; recheck before publish; stale runs cannot publish |
| Retry duplicates data | Deterministic overwrite of planned partitions, checkpoints, idempotency keys |
| Cost estimate looks precise but is not | Provenance/confidence and transparent formula; unknown values remain unknown |
| Local resource use too high | Small deterministic demo, local Spark mode, optional distributed profile |
| Scope expands too far | Core vs add-ons; do not implement add-ons until all acceptance tests pass |
| UI looks good but workflow is fake | E2E tests must call actual API, worker, Spark, Iceberg, Nessie, and MinIO |

---

## 25. Official technical references to consult during implementation

Use current official docs and verify their versions at implementation time; these are starting points, not permission to assume all versions are compatible:

- Claude Code project instructions / extension concepts: https://code.claude.com/docs/en/features-overview
- Claude Code custom subagents, model aliases, effort levels: https://code.claude.com/docs/en/sub-agents
- Apache Iceberg Spark writes and branch writes: https://iceberg.apache.org/docs/latest/spark-writes/
- Apache Iceberg Spark DDL and branching: https://iceberg.apache.org/docs/latest/spark-ddl/
- Project Nessie Spark + Iceberg integration: https://projectnessie.org/iceberg/spark/
- Project Nessie documentation: https://projectnessie.org/
- Apache Spark documentation: https://spark.apache.org/docs/latest/
- MinIO documentation: https://min.io/docs/
- PostgreSQL documentation: https://www.postgresql.org/docs/
- FastAPI documentation: https://fastapi.tiangolo.com/

### Compatibility implementation requirement

Before choosing image tags or Maven coordinates, inspect the current upstream compatibility table and official examples. Verify at minimum:

- Spark version ↔ Scala binary version ↔ Iceberg Spark runtime artifact;
- Spark/Iceberg ↔ Nessie integration/server/client versions;
- Java runtime compatibility;
- PySpark/Python version compatibility;
- Hadoop AWS/S3A dependencies ↔ MinIO endpoint usage;
- container architecture (arm64/amd64);
- whether the exact branch creation, Spark branch write, merge/publish, and hash-check APIs used by this implementation are supported.

Add a smoke test that exercises create branch → Spark write to branch → read branch → confirm main unchanged → publish/merge → confirm main changed. A compatibility claim without this executable test is insufficient.

---

## 26. Final instruction to Claude Code

Treat this spec as the product contract. Use judgement to resolve minor implementation details, but record material changes in ADRs. Prefer the smallest architecture that proves the hard engineering claims end to end. Work phase by phase, use Haiku for low-effort bounded tasks, Sonnet at medium effort for implementation, and Opus at high effort only for genuinely difficult correctness or architecture questions. Do not finish after writing documentation or creating a UI shell. Finish only when the complete guided backfill workflow works against real local Spark + Iceberg + catalog-branch infrastructure and the acceptance tests prove it.
