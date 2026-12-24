# Reflow — Product Requirements

Status: implemented. What each requirement is tested by is in [TESTING.md](TESTING.md). Measured figures are in [BENCHMARK.md](BENCHMARK.md).

Authoritative sources: `REVISED_PRODUCT_DIRECTION.md` (where it conflicts with the earlier spec, it wins), then `PROJECT_BUILD_SPEC.md`. Impact semantics: `docs/IMPACT_SEMANTICS.md`.

## 1. Positioning

Reflow is an impact-analysis and selective-recomputation engine for partitioned lakehouses built on Apache Spark and Apache Iceberg.

Given a data correction or a transformation change, Reflow finds the smallest set of output partitions that must be recomputed to be correct, explains why each partition is in the set, compares valid recomputation strategies by estimated cost, recomputes candidates on an isolated branch, and checks them against an independent full recomputation before anything is published.

Reflow is not a general orchestrator, a DAG viewer with a backfill button, or a replacement for Airflow, Dagster or SQLMesh. It does not infer exact impact from arbitrary Spark or Python code. Impact is exact only within declared, versioned contracts.

## 2. Problem

A correction to one date often needs more than that date redone:

- a trailing 30-day metric needs 30 output dates refreshed;
- a monthly aggregate needs the whole month rebuilt;
- a dimension change can touch every date in a fact-based aggregate;
- impact can spread across several layers;
- new data can land while a backfill runs;
- a failed retry must not duplicate rows or publish half a result.

Engineers today calculate these ranges by hand, rebuild too much, or miss partitions. Reflow makes the impact explicit and the recovery repeatable.

## 3. Goals

1. Show affected output partitions with their impact paths, read set and write set as separate results.
2. Find fact partitions that contain changed business keys, using a snapshot-aware key-to-partition index.
3. Propagate impact through same-partition, rolling-window, calendar-bucket, global, and key-filtered join rules, across several hops.
4. Fall back to a conservative scope, with a stated reason, whenever metadata or semantics are missing or stale.
5. Estimate cost for selective, range and full-table strategies, showing inputs and confidence.
6. Execute recomputation on an isolated catalog branch, with durable task state and retries.
7. Certify candidates against a full reference recomputation, including every partition, and produce a certificate.
8. Publish only after validation passes and the base head is unchanged, through an explicit user action.
9. Run locally with Docker Compose and free, open-source components.

## 4. Non-goals

- Orchestration or scheduling of production pipelines.
- Exact impact inferred from arbitrary SQL or Python.
- Multi-tenant SaaS, enterprise SSO, RBAC, production secrets management.
- Mandatory cloud account, paid service, or hosted database.
- Automatic publishing without approval.
- Distributed transactions across external systems.
- Full dbt compatibility in the core release. A dbt importer is an add-on.
- Support for every Spark SQL construct or every table format.

## 5. Personas

- **Data engineer (primary).** Fixes a bad partition or a transformation bug, selects the change, reviews the plan, runs the candidate, publishes.
- **Reviewer.** Reads the plan, its assumptions, and the certificate before approving a publish.
- **Operator.** Watches runs, task states, retries, and validation status; resumes or abandons a run.
- **Data-platform engineer.** Adds a model and declares its impact contracts without changing planner internals.

## 6. Flows

**F1 — Customer correction (join-aware).** Change customer `C101` from `Kolkata` to `Bengaluru`. Submit a `DIMENSION_ATTRIBUTE_CORRECTION`. Reflow uses the index to find the order-date partitions that contain `C101`, selects those complete dates in `gold.daily_customer_revenue`, propagates into `gold.customer_revenue_30d` (a changed date `D` affects `D` through `D+29`) and into `gold.monthly_region_revenue` (calendar bucket). The plan shows read set, write set, paths, and cost alternatives. Candidate runs on a branch, is certified, and is published only after the checks pass.

**F2 — Source partition correction with rolling window.** Correct `silver.orders` partition `D`. Select daily output `D`, rolling outputs `D` through `D+29`, and the monthly bucket. The read set for rolling outputs starts 29 days before the first output, so it is larger than the write set.

**F3 — Transformation logic change.** Change a declared revenue transformation version. Default scope is `ALL_HISTORY` unless a narrower scope is declared with a written reason. The plan shows why the impact is wider than a single partition, then runs and certifies it.

**F4 — Stale key index (negative).** Commit to `silver.orders` without rebuilding the index. A key correction must detect the stale index, refuse to use it to narrow impact, fall back to a conservative scope, and explain why. After a rebuild, the next plan may use the index.

**F5 — Fault injection.** A test-only fault makes the selective planner omit a date or the executor drop rows. The oracle must fail certification and block publication.

**F6 — Retry and recovery.** A failed or interrupted run resumes or is abandoned without touching `main`. A retry rewrites the same planned partitions.

## 7. Requirements

**Functional**
- FR-1 Model registry with typed impact contracts, loaded from versioned configuration.
- FR-2 Change request types: source partition correction, late-arriving data, business key correction, dimension attribute correction, transformation logic change, schema change.
- FR-3 Impact planning returns, per partition: the impact path, the contract and index snapshot used, and whether the result is exact or conservative.
- FR-4 Read set and write set are separate fields in every plan.
- FR-5 Key-to-partition index built from Iceberg data, with snapshot, spec, key type and normalisation version recorded.
- FR-6 Index lookup is used only when all five validity conditions hold.
- FR-7 Strategy comparison across selective, range and full-table, with the formula and inputs shown.
- FR-8 Candidate execution on an isolated branch; static whole-partition overwrite; durable task state.
- FR-9 Independent full-reference recomputation; canonical comparison of every partition.
- FR-10 Publish is an explicit action, refused when the base head moved or a mandatory check failed.
- FR-11 Correctness certificate in JSON and Markdown.
- FR-12 CLI and REST API for every demo path; every visible UI control calls a real endpoint.

**Non-functional**
- NFR-1 API restart does not lose plans or run state.
- NFR-2 Duplicate requests with the same idempotency key do not start duplicate work.
- NFR-3 Planner works on partition ranges, not raw data, and paginates long lists.
- NFR-4 Local-first; no required paid service.
- NFR-5 Logs are structured and carry IDs, counts and metadata, not row contents.
- NFR-6 Estimates are labelled as estimates and carry their inputs and confidence.
- NFR-7 Security posture as described in `docs/SECURITY.md`.

## 8. Acceptance criteria

Taken from `REVISED_PRODUCT_DIRECTION.md` sections 14.5 and 20. A reviewer following the README must be able to:

1. start the whole local stack with one documented command;
2. generate deterministic synthetic data and materialise the Iceberg tables;
3. build and inspect a real key-to-partition index;
4. run the customer-region correction demo;
5. see the planner select only the correct fact/date partitions when the index is valid;
6. see complete output partitions selected for rewrite;
7. inspect rolling-window downstream propagation;
8. compare selective, range and full-table estimates;
9. execute the candidate on an isolated reference;
10. see exact correctness-oracle results;
11. publish only after validations pass;
12. inspect and download the correctness certificate;
13. run the stale-index negative demo and see conservative fallback;
14. run the fault-injection test and see publication blocked.

Automated tests must cover these paths. A manual demo alone is not enough.

Project-level conditions (section 20): the product is positioned as an impact-analysis engine; the customer correction works end to end; the index is built from data and is snapshot-aware; stale metadata causes conservative fallback, never a smaller unsafe set; read and write sets are distinct; rolling and calendar propagation are tested; the optimizer explains its choice; candidate execution is isolated and publication is blocked when stale or invalid; the oracle catches deliberate omissions; the README reproduces the demo; every resume claim is backed by working code and measured results.

## 9. Correctness boundaries

- Exactness holds only within declared contracts. The oracle tests that the contracts are right for the demo data; it does not prove them in general.
- Unknown or unsupported semantics widen the impact set and show a warning.
- Non-equi joins, UDF joins, fuzzy matching, and many-to-many bridges are unsupported and declared as unknown.
- Multi-table publication is not atomic across tables beyond what the catalog CAS provides. This limit is documented in the compatibility and execution docs.

## 10. Risks

| Risk | Mitigation |
|---|---|
| Spark, Iceberg or Nessie version mismatch | Pinned, tested matrix; startup check with a clear error |
| Incorrect propagation | Explicit contracts, conservative default, full-reference oracle, boundary tests |
| Read range mistaken for write range | Separate fields; rolling-window tests |
| Publish overwrites newer data | Base hash recorded and rechecked; stale runs cannot publish |
| Retry duplicates data | Static overwrite of planned partitions; checkpoints; idempotency keys |
| Estimate looks precise but is not | Inputs, confidence and provenance shown; unknowns stay unknown |
| Scope grows past the core | Add-ons deferred until core acceptance passes |
| UI looks complete but is not wired | E2E tests call the real API, worker, Spark, Iceberg, Nessie and MinIO |

## 11. Success metrics

No targets are set in advance. Each run records the following, with hardware, data volume, Spark configuration and benchmark mode:

- total fact partitions; partitions containing changed keys; unrelated partitions excluded;
- selected read and write partitions;
- selective versus full-table bytes read and written (measured);
- estimated versus actual runtime and I/O;
- correctness-oracle result;
- behaviour under stale-index fallback;
- behaviour when the oracle detects an injected defect.

Values are reported only when measured.

## 12. Roadmap

Add-ons are listed in `docs/ADD_ON_ROADMAP.md`. None is started before the core acceptance criteria pass.
