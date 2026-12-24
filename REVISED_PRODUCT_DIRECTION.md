# Reflow — Revised Product Direction & Standout Feature Specification

**Document type:** Product specification amendment / implementation directive  
**Applies to:** `PROJECT_BUILD_SPEC.md` and the original Reflow implementation plan  
**Status:** This amendment is authoritative for product positioning, core differentiators, feature priorities, and acceptance criteria.  
**Primary objective:** Make Reflow a genuinely differentiated data-engineering project rather than a smaller clone of an orchestration or backfill product.

> **Instruction to Claude Code:** Read this document together with `CLAUDE.md` and `PROJECT_BUILD_SPEC.md`. Where this amendment conflicts with the original build spec, follow this amendment. Preserve compatible requirements from the original spec. Update the architecture, ADRs, agents, implementation plan, API contracts, data model, tests, and README to reflect this revised direction before implementing the affected features. Do not merely append this document to the docs and continue building the old product unchanged.

---

## 1. Executive decision

Reflow must not be positioned as a generic backfill orchestrator, DAG viewer, or Airflow/Dagster/SQLMesh replacement.

The revised product is:

> **An impact-analysis and selective-recomputation engine for partitioned lakehouses. Given a data correction or transformation change, Reflow determines the smallest *provably safe* set of output partitions that must be recomputed, explains why each partition is affected, chooses an economical valid recomputation strategy, and verifies the result against a correctness reference.**

The signature capability is **join-aware, data-dependent partition impact analysis**. Reflow should reason about which physical partitions contain records associated with changed business keys, then propagate those affected partitions through declared downstream transformations such as daily aggregates, rolling windows, and calendar rollups.

This is the main differentiator. A polished DAG interface is useful, but it is not the product's central innovation.

### Product identity

- Product name: **Reflow**
- Descriptor: **Join-aware impact analysis and selective recomputation for lakehouses**
- Primary data platform: Apache Spark + Apache Iceberg
- Catalog/isolated execution: Project Nessie, subject to verified compatibility
- Primary demo: synthetic e-commerce customer, order, refund, and revenue datasets
- Deployment: local-first, free/open-source components; no mandatory cloud account or paid service

### What Reflow is not

- Not a general-purpose scheduler or orchestration replacement.
- Not a generic DAG visualizer with a backfill button.
- Not a tool that claims to infer exact effects from arbitrary Spark/Python code.
- Not a query optimizer for arbitrary SQL.
- Not a system that rewrites only changed rows when the physical table operation requires complete partition replacement.

Reflow may integrate with Airflow, dbt, or CI systems, but those systems remain responsible for their normal orchestration/modeling workflows.

---

## 2. Why the product needs this change

Existing data platforms already offer overlapping functionality for DAG dependencies, partition mappings, historical execution, and downstream backfills. Reflow therefore needs a narrower and deeper technical identity.

The product must go beyond this generic workflow:

1. Find downstream nodes in a DAG.
2. Expand a date range through configured partition mappings.
3. Estimate a run.
4. Execute tasks.

The distinctive workflow is:

1. Classify *what changed*.
2. Identify changed business keys, source partitions, or transformation scope.
3. Use versioned metadata and data-derived indexes to discover which physical partitions contain affected records.
4. Propagate impact through joins, aggregations, rolling windows, calendar buckets, and downstream dependencies.
5. Distinguish the partitions that must be read from the partitions that must be rewritten.
6. Compare valid execution strategies using explicit cost assumptions.
7. Recompute candidate output partitions in isolation.
8. Certify candidate correctness against a full or independently computed reference.

The implementation should make these steps visible, testable, and explainable.

---

## 3. Revised product requirements and terminology

### 3.1 Core concepts

Use the following terms consistently in code, API responses, UI, and documentation.

- **Change event:** A declared change to source data, a business key/attribute, transformation logic, or schema.
- **Changed key set:** The set of business/join keys whose associated records may have changed.
- **Source partition:** A physical/logical partition in an input model, such as `event_date=2026-12-01`.
- **Affected partition:** A partition whose output may change because of the change event.
- **Read set:** Input partitions that must be read to calculate affected output partitions. This can be larger than the output write set.
- **Write set:** Complete output partitions that must be replaced to produce correct table contents.
- **Impact path:** The explainable chain of models, edges, rules, keys, and partition calculations that caused a partition to be selected.
- **Key-to-partition index:** An index mapping a join/business key to the partitions in which that key occurs in a particular model snapshot.
- **Impact contract:** Versioned metadata declaring how an upstream change can affect a downstream model.
- **Correctness oracle:** An independent full/reference recomputation used to verify the selective result.
- **Plan confidence:** A clear indication of whether an impact result is exact within supported contracts, conservative, or unknown.

### 3.2 Core outcomes

For every plan, Reflow must be able to answer:

1. What changed and how was that change classified?
2. Which keys and/or source partitions were affected?
3. Which downstream model partitions are in the write set?
4. Which input partitions are in the read set?
5. Why was each partition included?
6. Which contracts and index snapshots were used?
7. Are any contracts, indexes, or semantics unsupported or stale?
8. What are the cost estimates and their confidence?
9. Which recomputation strategy was selected and why?
10. Did the selective result match the correctness reference?

A plan that cannot answer these questions must be marked incomplete or conservative; it must not silently claim an exact minimal plan.

---

## 4. Change classification engine — core requirement

Reflow must represent the nature of a change explicitly. Do not treat every backfill as a changed date range.

### 4.1 Supported change types for v1

| Change type | Example | Required impact behavior |
|---|---|---|
| `SOURCE_PARTITION_CORRECTION` | Incorrect orders for one event date | Start from the changed source partition and propagate through downstream impact contracts. |
| `BUSINESS_KEY_CORRECTION` | A customer's region, tier, or status is corrected | Use the changed key set and key-to-partition indexes to discover affected fact/output partitions. |
| `DIMENSION_ATTRIBUTE_CORRECTION` | A customer's region changes and region is used in downstream grouping | Find fact partitions containing that customer; recompute complete affected aggregate partitions. |
| `TRANSFORMATION_LOGIC_CHANGE` | Revenue/refund formula changes | Use the model's declared historical recomputation scope; default to all required historical partitions when scope is unknown. |
| `SCHEMA_CHANGE` | Column type/name/meaning changes | Follow declared column/model dependencies; use conservative downstream expansion when semantics are unsupported. |
| `LATE_ARRIVING_DATA` | An old business-date event arrives today | Use business/event-time partition semantics, not merely ingestion date, and propagate through downstream windows. |

### 4.2 Change request contract

Define a typed, validated `ChangeRequest` containing at least:

- `change_id`
- `change_type`
- `source_model`
- `reason` / human-readable description
- `source_snapshot_id` or source version where available
- `changed_partitions` (optional, typed values)
- `changed_keys` (optional typed values or a reference to a staged key set)
- `changed_columns` (optional)
- `effective_from` / `effective_to` (optional)
- `requested_by` (local demo user/system)
- `created_at`
- `metadata` (typed JSON object with schema validation)

Reject malformed or ambiguous requests. If a required field for a change type is absent, return a useful validation error rather than guessing.

### 4.3 Historical scope for logic changes

Every model must declare its default logic-change scope, such as:

- `ALL_HISTORY`
- `FROM_EFFECTIVE_DATE`
- `EXPLICIT_PARTITION_RANGE`
- `CUSTOM_CONTRACT`

For example, a change to a revenue calculation may require a full historical recomputation, while a correction to a rule introduced on a known effective date may only affect data from that date onward. The user must be able to inspect and override the scope with an explicit reason. An override must be recorded in the plan audit.

---

## 5. Signature feature: join-aware, data-dependent partition impact analysis

### 5.1 Required behavior

Reflow must support equi-join impact analysis where a changed key in one model is joined to another model using a declared key relationship.

Example:

- `silver.customers` contains customer attributes.
- `silver.orders` contains order records and is partitioned by `order_date`.
- `gold.daily_customer_revenue` aggregates orders by date, customer, and region.
- Customer `C101` is corrected from region `Kolkata` to region `Bengaluru`.

The planner should identify which order-date partitions contain `C101`, then determine which daily aggregate output partitions may change. If the customer participated in orders on December 1, 5, and 20, the daily aggregate partitions for those dates are affected. It should not automatically mark every historical date if the key-to-partition index is complete and valid.

### 5.2 Important physical correctness rule

**Finding affected keys does not mean Reflow can rewrite only those rows.**

If the output table is physically partitioned by date and the write operation replaces a complete date partition, Reflow must rebuild the complete contents of each selected date partition. A customer-level correction may identify only three affected dates, but the output write set consists of all rows belonging to those three date partitions.

The planner must separately report:

- affected business keys;
- affected logical rows, if known;
- output partitions selected for replacement;
- complete input/read partitions needed to rebuild those outputs;
- expected files/bytes read and written.

Never label a key-filtered row subset as a safe partition overwrite unless the storage/write strategy explicitly supports and validates that operation.

### 5.3 Key-to-partition index

Implement a real, persisted key-to-partition index for the demo. It must not be a hard-coded mapping or an in-memory dictionary populated only by the demo script.

Suggested logical key:

`(model_id, join_column, normalized_key, table_snapshot_id, partition_spec_version)`

Suggested value:

- set/list of partition values where the key occurs;
- optional row count for that key/partition;
- index build time;
- source table snapshot ID;
- partition spec/version;
- key normalization/version information;
- index status and completeness metadata.

Implementation guidance:

- Build the index by scanning the relevant Spark/Iceberg table and grouping distinct join keys by physical partition values.
- Persist index entries in PostgreSQL for the local demo, or in a documented compact storage representation if measurement shows PostgreSQL is unsuitable. Do not add a paid external indexing service.
- Incrementally refresh affected index entries after successful model materialization where practical; a full rebuild command must also exist.
- Keep the index tied to the exact Iceberg snapshot and partition specification against which it was built.
- Use deterministic key normalization and document case, null, type, and encoding behavior.
- Avoid logging raw personal/business keys unnecessarily; synthetic demo keys are acceptable.

### 5.4 Index validity and conservative fallback

Before using an index, verify:

1. The model/table snapshot matches the index's recorded snapshot, or the index has a verified incremental update through the current snapshot.
2. The partition specification has not changed without rebuilding/reconciling the index.
3. The join-column type and normalization version match.
4. The index is marked complete, not partial or failed.

If any condition fails:

- mark the index stale/unknown;
- do not use it to reduce the blast radius;
- fall back to a safe conservative partition scope (configured full dependent range or full dependent table);
- show the reason and fallback in the plan;
- offer an index rebuild action.

A stale index must never cause an underestimation of affected data.

### 5.5 v1 supported join semantics

Support and test:

- equi-join from a dimension key to a fact-table foreign key;
- one-to-many dimension-to-fact relationships;
- changed key sets containing one or more keys;
- propagation from affected fact partitions into date-partitioned aggregates;
- composite join keys only if implemented with unambiguous typed normalization and tests.

Do not claim exact support for non-equi joins, arbitrary UDF-based joins, fuzzy matching, or complex many-to-many bridge semantics in v1. For unsupported join semantics, conservatively expand the impact and explain why.

### 5.6 Explainability

For each selected partition, provide a machine-readable and UI-readable explanation such as:

```text
Partition gold.daily_customer_revenue/metric_date=2026-12-05 was selected because:
- change request CHG-104 corrected customer key C101 in silver.customers;
- impact contract customers_to_orders uses equi-join customers.customer_id = orders.customer_id;
- key-to-partition index for silver.orders at snapshot <snapshot-id> maps C101 to order_date=2026-12-05;
- downstream aggregate writes complete metric_date partitions;
- therefore metric_date=2026-12-05 is in the output write set.
```

The actual UI may use a shorter display with an expandable calculation trace. The API must preserve the structured explanation.

---

## 6. Impact contracts and partition propagation

### 6.1 Declarative contracts are mandatory

Reflow must not attempt to infer arbitrary Spark code semantics and then claim exactness. Model dependencies must declare an impact contract. Contracts should be versioned and validated at registration time.

Each edge contract should include:

- upstream model and downstream model;
- dependency type;
- join keys when relevant;
- upstream/downstream partition columns;
- propagation rule and required parameters;
- read-set expansion rule;
- whether key-to-partition index is required;
- supported/unsupported status;
- contract version and effective timestamp.

### 6.2 v1 edge rule types

Implement at minimum:

1. `SAME_PARTITION`: input partition `D` affects output partition `D`.
2. `ROLLING_WINDOW`: input changes propagate to all output dates whose declared window includes the changed date(s).
3. `CALENDAR_BUCKET`: map input dates to day/week/month/quarter buckets according to declared calendar and timezone rules.
4. `GLOBAL_DEPENDENCY`: any upstream change affects all downstream partitions in the configured scope.
5. `KEY_FILTERED_JOIN`: use changed keys and a key-to-partition index to identify affected partitions in the joined model.
6. `KEY_FILTERED_JOIN_THEN_PARTITION`: use key-to-partition lookup, then map found partitions through a downstream partition rule.
7. `UNKNOWN_OR_UNSUPPORTED`: conservative expansion; no false precision.

### 6.3 Rolling-window semantics

Use an explicit convention in contracts. For a trailing 30-calendar-day output metric at date `T`, its read interval is `[T-29 days, T]`. Therefore, a correction to input date `D` can affect output dates `D` through `D+29 days`.

The planner must distinguish:

- changed input date(s);
- output date(s) affected;
- complete input read range for each output date;
- output partitions to overwrite.

Include boundary tests for month/year changes, leap days, timezone/day-boundary handling where supported, and inclusive/exclusive interval mistakes.

### 6.4 Multi-hop propagation

The impact analyzer must propagate through multiple model layers until no new affected partitions are discovered. It must:

- detect cycles and reject invalid dependency graphs;
- preserve impact provenance through every hop;
- deduplicate partitions while retaining multiple impact paths;
- stop expansion only when a fixed point is reached;
- enforce configured safety limits and switch to a conservative scope if expansion exceeds them;
- show which contract caused each expansion.

---

## 7. Revised cost-based recomputation optimizer

The current basic cost estimator should be upgraded into a **strategy selector**. It should not only report a number; it should recommend a valid recomputation strategy and explain the decision.

### 7.1 Strategies to compare

For each impacted model, compare applicable strategies such as:

- `SELECTIVE_PARTITION_RECOMPUTE`: rebuild only selected output partitions.
- `PARTITION_RANGE_RECOMPUTE`: rebuild a wider contiguous range if it has lower estimated overhead or is required by semantics.
- `FULL_TABLE_RECOMPUTE`: rebuild the entire output table when selective execution is not worthwhile or safe.

Do not offer a strategy that violates the model's impact contract or output-write semantics.

### 7.2 Cost inputs

Use, in descending order of preference:

1. Iceberg metadata and actual file sizes for affected partitions.
2. Recorded row counts/file sizes from prior materializations.
3. Historical Reflow run measurements for the same model/operation.
4. Configured benchmark throughput for the local Spark profile.
5. Conservative defaults marked as low confidence.

Estimate and report:

- input bytes to read;
- output bytes to write;
- number of input/output partitions;
- files scanned and rewritten where metadata supports it;
- fixed job startup overhead;
- estimated Spark compute duration;
- strategy assumptions and confidence.

### 7.3 Decision function

Implement a documented deterministic decision function that selects the lowest-estimated-cost **valid** strategy, with a configurable safety margin. It may use a simple transparent formula in v1; do not pretend to be an ML optimizer.

The decision must account for:

- fixed Spark startup cost;
- file/partition overhead;
- estimated bytes read and written;
- partition skew where available;
- strategy-specific extra work;
- safety/contract constraints.

Display the alternatives and why the winner was chosen. Example:

| Strategy | Estimated bytes read | Estimated bytes written | Estimated duration | Valid? |
|---|---:|---:|---:|---|
| Selective | 12 GB | 3 GB | 4 min | Yes |
| Range | 40 GB | 9 GB | 8 min | Yes |
| Full table | 180 GB | 45 GB | 27 min | Yes |

All values in product examples must be marked illustrative unless generated by an actual run.

### 7.4 Estimate calibration

Persist observed execution measurements and compare them with estimates. Show estimate-vs-actual error. A later add-on may adjust throughput factors from history, but v1 must remain explainable and deterministic.

---

## 8. Correctness certification — make this a signature feature

A successful Spark job is not proof that a selective recomputation was correct. Reflow must include an independent correctness check.

### 8.1 Required validations

For a completed candidate run:

1. Recompute the affected target partitions using the selective plan.
2. Independently compute a reference result for the same affected outputs from the complete required input scope, without reusing the selective result as its own oracle.
3. Compare canonicalized rows or deterministic row hashes, including null semantics and duplicate multiplicity.
4. Compare row counts and selected business aggregates as additional diagnostics.
5. Verify output partition set matches the planned write set.
6. Verify partitions outside the write set did not change on the candidate branch, unless an explicitly declared operation requires them to change.
7. Verify schema, uniqueness, null, and model-specific invariants.
8. Store validation results, reference method, source snapshots, and hashes in the run audit.

For small synthetic demo data, exact row-level comparison is required. For large benchmark mode, an explicitly configured scalable validation may be used, but it must be labeled as probabilistic/partial when it is not an exact full comparison.

### 8.2 Full-recomputation oracle

Implement a repeatable oracle mode:

- calculate the reference output for affected partitions from all input records required by the model semantics;
- do not use the key-to-partition index to restrict the reference input in a way that could repeat the planner's mistake;
- compare reference and selective outputs deterministically;
- provide a deliberate fault-injection test where the planner omits an affected partition or the executor omits rows, and prove the oracle catches it.

The oracle may run on a separate scratch location/branch. Document compute overhead and do not make a false claim that this is free.

### 8.3 Correctness certificate

Generate a downloadable JSON and Markdown certificate containing:

- change request and plan IDs;
- source/table snapshot identifiers;
- model/partition read and write sets;
- impact contracts and index versions used;
- plan confidence and fallback warnings;
- selected strategy and estimate/actual measurements;
- execution tasks and retries;
- validation checks and results;
- exact comparison/hash summary;
- candidate and production catalog references/hashes;
- publish outcome and timestamp.

Use a stable schema/version for certificates so they can be inspected outside the UI.

---

## 9. Safe execution and publication requirements

Retain the original specification's isolated execution and publish-gate requirements, with these clarifications:

- Create an isolated candidate reference from a recorded production base hash/commit.
- Execute writes only against the candidate reference.
- Record the exact input snapshots used by each task.
- Verify that each physical output partition is fully rewritten according to its table/write semantics.
- Run correctness certification before publish.
- Before publishing, verify that the production reference still points to the recorded base. If not, block publication and mark the candidate stale.
- Require an explicit re-plan/rebase workflow; never silently merge a stale candidate.
- Persist each state transition so process restarts do not lose run state.

Do not claim that Nessie branching creates an ACID transaction across arbitrary external systems. Verify the precise behavior of the selected Nessie, Iceberg, and Spark versions. Document what is and is not atomic. If a multi-table publish guarantee cannot be achieved, make the limitation explicit and implement a safe publication protocol with recovery/audit state.

---

## 10. Revised synthetic domain and guided demo

Use a domain that proves join-aware impact, not just date-range propagation.

### 10.1 Required tables

At minimum:

1. `silver.customers` — dimension table with `customer_id`, `region`, `customer_tier`, `updated_at`.
2. `silver.orders` — fact table with `order_id`, `customer_id`, `order_date`, `order_amount`, `status`, `source_event_id`.
3. `gold.daily_customer_revenue` — date-partitioned aggregate grouped by customer and region.
4. `gold.customer_revenue_30d` — date-partitioned trailing 30-day aggregate.
5. `gold.monthly_region_revenue` — month-partitioned aggregate grouped by region.

Optional supporting models:

- `bronze.orders_raw` for raw event ingestion and deduplication.
- `gold.daily_region_kpis` for additional aggregate fanout.

### 10.2 Mandatory demo scenario A: dimension correction / join-aware impact

1. Generate deterministic synthetic customers and orders across a configurable historical date range.
2. Materialize `silver.orders` partitioned by `order_date`.
3. Build the key-to-partition index mapping `customer_id` to order-date partitions.
4. Change customer `C101` from `Kolkata` to `Bengaluru`.
5. Submit a `DIMENSION_ATTRIBUTE_CORRECTION` change request for `C101`.
6. Reflow looks up the fact partitions containing `C101` using the index.
7. Reflow selects the corresponding complete date partitions in `gold.daily_customer_revenue` for replacement.
8. Propagate those changes into `gold.customer_revenue_30d` using its trailing-window contract. A changed daily input date `D` affects rolling output dates `D` through `D+29` for the defined trailing window.
9. Propagate into `gold.monthly_region_revenue` using calendar-bucket semantics.
10. Show exact impact paths, read set, write set, cost alternatives, and confidence.
11. Execute on an isolated candidate branch.
12. Run correctness certification against a full reference recomputation.
13. Publish only after validation and stale-head checks pass.

The demo must visibly show that the key index avoided selecting unrelated historical fact dates, while complete affected output partitions were rebuilt.

### 10.3 Mandatory demo scenario B: source partition correction with rolling window

1. Correct an `silver.orders` date partition `D`.
2. Select the corresponding daily aggregate output partition.
3. Select trailing 30-day aggregate output dates `D` through `D+29` according to the declared convention.
4. Select all required input/read partitions for those outputs, which can extend before `D`.
5. Explain the difference between read set and write set.

### 10.4 Mandatory demo scenario C: transformation logic change

1. Change a declared revenue transformation version.
2. Apply its configured historical scope (default `ALL_HISTORY` unless a valid narrower scope is explicitly declared).
3. Show why the impact is broader than a single source partition correction.
4. Execute and certify the result.

### 10.5 Mandatory negative demo: stale key index

1. Modify or append to the fact table so its snapshot changes without updating the index.
2. Submit a key correction.
3. Reflow must detect index staleness.
4. It must refuse to use the stale index to narrow impact.
5. It must fall back to a conservative scope and explain the reason.
6. Rebuild the index and demonstrate that a subsequent plan can use it safely.

### 10.6 Mandatory fault-injection demo

Introduce a test-only fault where the selective planner omits one affected date or the executor drops rows. The correctness oracle must fail the certification and block publication.

---

## 11. Revised architecture

Retain the original local-first stack where compatible. Add the following first-class components.

### 11.1 Impact Analyzer

Responsibilities:

- classify the change request;
- load and validate versioned impact contracts;
- compute source partition/key scope;
- query valid key-to-partition indexes;
- propagate impact through the DAG to a fixed point;
- calculate distinct read and write sets;
- retain structured impact provenance;
- downgrade confidence and conservatively expand when metadata is unknown/stale.

### 11.2 Key-to-Partition Index Service

Responsibilities:

- build indexes from actual Iceberg/Spark data;
- persist index metadata and entries;
- associate every index with table snapshot and partition spec versions;
- refresh or invalidate indexes after materializations;
- expose freshness/completeness status;
- provide lookup metrics and rebuild operations.

### 11.3 Cost Strategy Optimizer

Responsibilities:

- estimate valid selective, range, and full-table strategies;
- use Iceberg file/partition metadata and measured run history;
- model fixed startup and I/O overhead;
- choose the lowest-cost valid strategy with a configured safety margin;
- explain assumptions and confidence;
- persist estimate versus actual.

### 11.4 Execution Planner and Spark Executor

Responsibilities:

- convert the selected plan into durable model/partition tasks;
- order tasks according to the model dependency graph;
- execute Spark transformations with declared contracts;
- use candidate catalog references;
- replace complete output partitions where required;
- persist progress, heartbeats, retries, and logs.

### 11.5 Correctness Certification Service

Responsibilities:

- run an independent reference computation;
- compare canonical row results and partition contents;
- verify untouched partitions;
- execute configured data quality checks;
- produce the correctness certificate;
- block publish on any required validation failure.

### 11.6 Revised topology

```text
                 ┌──────────────────────────────┐
                 │ React + TypeScript UI        │
                 │ Change / Impact / Cost / Run │
                 │ Read-set & Write-set views   │
                 └──────────────┬───────────────┘
                                │ REST
                 ┌──────────────▼───────────────┐
                 │ FastAPI Control Plane        │
                 │ Change Registry / Plans      │
                 │ Approval / Run State         │
                 └───────┬─────────────┬────────┘
                         │             │
               ┌─────────▼───────┐  ┌──▼──────────────────┐
               │ PostgreSQL      │  │ Impact Analyzer     │
               │ contracts       │  │ change classification│
               │ key indexes     │  │ key/partition lookup│
               │ plans/runs      │  │ fixed-point propagate│
               └─────────────────┘  └──────────┬──────────┘
                                               │
                                    ┌──────────▼──────────┐
                                    │ Cost Strategy       │
                                    │ Optimizer           │
                                    └──────────┬──────────┘
                                               │
                                    ┌──────────▼──────────┐
                                    │ Durable Worker      │
                                    │ Spark Executor      │
                                    └─────┬──────────┬────┘
                                          │          │
                                  ┌───────▼───┐  ┌───▼─────────┐
                                  │ Nessie    │  │ MinIO / S3  │
                                  │ candidate │  │ Iceberg data│
                                  └───────────┘  └─────────────┘
                                          │
                                    ┌─────▼────────────┐
                                    │ Correctness      │
                                    │ Certification    │
                                    └──────────────────┘
```

### 11.7 Technology discipline

- Keep the existing free/local-first technologies unless a verified compatibility issue requires a change.
- Do not add Kafka, Redis, Airflow, or extra infrastructure merely to increase the technology list. They are optional integrations, not core dependencies for this product.
- The project must work end-to-end on a laptop with documented resource requirements.
- Prefer deterministic synthetic data and reproducible tests.
- Verify Spark/Iceberg/Nessie compatibility against official documentation and pin tested versions. Do not guess version combinations.

---

## 12. API and data-model additions

Claude Code must design exact schemas and migrations, but the implementation must represent these concepts explicitly.

### 12.1 New/updated entities

- `change_requests`
- `impact_contracts`
- `impact_contract_versions`
- `key_partition_indexes`
- `key_partition_index_entries` (or an equivalent scalable representation)
- `impact_plans`
- `impact_partitions`
- `impact_paths`
- `strategy_estimates`
- `execution_runs`
- `execution_tasks`
- `validation_results`
- `correctness_certificates`
- `table_snapshot_registry`

Include foreign keys, useful indexes, uniqueness constraints, timestamps, state enums, and migration tests. Avoid storing unbounded row-level data in the metadata database; store key-index entries at the granularity justified by the demo and document the scaling trade-off.

### 12.2 Required API capabilities

At minimum, provide endpoints (exact route naming may follow project conventions) for:

- create/list/get change requests;
- register/list/validate impact contracts;
- build/rebuild/check key-to-partition indexes;
- preview an impact plan;
- inspect partition impact paths and read/write sets;
- compare recomputation strategies and estimates;
- approve/start/cancel a run;
- inspect run status, task status, and logs;
- run or inspect correctness certification;
- publish a validated candidate;
- inspect/download the correctness certificate;
- inspect snapshots, index freshness, and audit history.

All long-running work must be asynchronous and persisted. Preview endpoints must not mutate production data.

### 12.3 Plan response requirements

A plan response must contain at least:

- change request summary and classification;
- plan status and confidence;
- base source/catalog snapshots;
- impacted models in dependency order;
- per-model read partitions;
- per-model write partitions;
- affected keys summary (redacted or summarized where appropriate);
- impact paths/reasons;
- contract versions;
- key-index IDs, snapshots, and freshness;
- conservative fallbacks/warnings;
- candidate strategies and cost estimates;
- selected strategy and selection rationale;
- limits/truncation warnings, if any.

---

## 13. UI requirements for the revised differentiator

Do not spend most of the frontend effort on a generic home dashboard. The UI must make the new technical behavior immediately understandable to a reviewer.

### 13.1 Change request screen

- Select change type.
- Select source model.
- Enter partition range, changed keys, changed columns, and/or effective date as required by type.
- Enter a reason.
- Validate before planning.
- Provide a seeded demo shortcut for the customer-region correction.

### 13.2 Impact analysis screen

Show:

- dependency graph with impacted nodes highlighted;
- selected partition counts by model;
- read set versus write set as distinct sections;
- key-to-partition lookup result and index freshness;
- impact path explanation for a selected partition;
- warnings for unsupported contracts or conservative expansion;
- counts of unrelated partitions avoided by the valid key index.

### 13.3 Strategy comparison screen

Show a side-by-side comparison of selective, range, and full-table strategies, with:

- estimated bytes read/written;
- files/partitions touched;
- duration estimate;
- confidence and assumptions;
- selected strategy and explanation.

### 13.4 Execution and correctness screen

Show:

- model/partition tasks and status;
- retries, durations, and logs;
- candidate branch/reference;
- validation checks;
- selective-versus-reference comparison;
- untouched partition verification;
- publish gate and stale-head status;
- downloadable correctness certificate.

Avoid decorative charts that do not help explain impact, cost, correctness, or operational state.

---

## 14. Test strategy and acceptance criteria

The revised project is not complete until the following behaviors are tested automatically.

### 14.1 Unit tests: impact contracts

- `SAME_PARTITION` maps exact dates correctly.
- `ROLLING_WINDOW` maps a changed date `D` to the correct output dates for inclusive/exclusive conventions.
- `CALENDAR_BUCKET` handles month/year boundaries and leap years.
- `GLOBAL_DEPENDENCY` expands as configured.
- Unknown rules conservatively expand.
- Multi-hop propagation reaches a fixed point and retains provenance.
- Cycles are rejected.
- Expansion safety limits trigger a conservative fallback rather than truncating silently.

### 14.2 Unit/integration tests: join-aware analysis

- One changed customer key maps to exactly the fact partitions where it appears.
- Multiple changed keys union partition results without duplicate partitions.
- Keys absent from the fact table produce an empty fact partition set with an explanation.
- A dimension correction affecting three order dates selects those three complete aggregate date partitions, not three customer rows.
- The impact then propagates through rolling-window and monthly aggregate contracts.
- Null keys and type mismatches follow documented behavior.
- Composite keys, if supported, cannot collide due to ambiguous string concatenation.
- A stale index is rejected and causes conservative expansion.
- A partition spec change invalidates or rebuilds the index.
- An index build failure never marks an index complete.

### 14.3 Cost optimizer tests

- Selective strategy wins when its measured/estimated cost is lower and it is valid.
- Full-table strategy wins when selective overhead makes it more expensive.
- Invalid strategies are excluded regardless of estimated cost.
- Low-confidence estimates are clearly labeled.
- Strategy selection is deterministic for the same inputs/configuration.
- Estimate-versus-actual measurements are persisted.

### 14.4 Correctness oracle tests

- Selective output matches full reference output for the customer correction demo.
- Selective output matches full reference output for a rolling-window correction.
- Duplicate rows and null values are compared with correct multiplicity/semantics.
- A deliberately omitted affected partition fails certification.
- A deliberately dropped row fails certification.
- A changed untouched partition fails certification unless explicitly expected.
- Validation failure blocks publish.

### 14.5 End-to-end acceptance criteria

A reviewer following the README must be able to:

1. Start the entire local stack with one documented command.
2. Generate deterministic synthetic data.
3. Materialize the demo Iceberg tables.
4. Build and inspect a real key-to-partition index.
5. run the customer-region correction demo;
6. see the planner select only the correct affected fact/date partitions when the index is valid;
7. see complete output partitions selected for rewrite;
8. inspect rolling-window downstream propagation;
9. compare selective, range, and full-table strategy estimates;
10. execute the candidate recomputation on an isolated reference;
11. see exact correctness-oracle results;
12. publish only after validations pass;
13. inspect/download the correctness certificate;
14. run the stale-index negative demo and see conservative fallback;
15. run the fault-injection test and see publication blocked.

The project must also have automated tests for these paths. A successful manual demo alone is insufficient.

---

## 15. Add-on roadmap after the revised core works

These are enhancements, not prerequisites for the initial working product.

| Add-on | Description | Why it adds value | Priority |
|---|---|---|---|
| dbt manifest importer | Read dbt model/dependency metadata; require explicit impact contracts for missing partition/join semantics | Easier integration with real transformation projects | P1 |
| SQLGlot lineage suggestions | Parse supported SQL to suggest joins, filters, and dependencies; require engineer approval | Reduces manual metadata entry without claiming certainty | P1 |
| Airflow adapter | Trigger/monitor existing DAG tasks or send run callbacks; Airflow remains the orchestrator | Fits existing production stacks | P1 |
| GitHub Actions check | Produce a change-impact report for model/contract changes in pull requests | Shift-left review of data impact | P1 |
| OpenLineage adapter | Import run metadata and enrich observed lineage | Better operational context | P2 |
| Adaptive cost calibration | Use actual run measurements to improve estimates | More useful cost strategy selection | P2 |
| Index maintenance advisor | Recommend rebuild/refresh when index freshness or query benefit degrades | Makes index lifecycle operational | P2 |
| Join coverage profiler | Measure unmatched keys, null keys, skew, and key cardinality | Better confidence and data-quality diagnosis | P2 |
| More join types | Carefully add supported many-to-many/bridge patterns with conservative semantics | Broader applicability | P3 |
| AWS benchmark profile | Optional S3/EMR benchmark using the user's credentials | Demonstrates deployment portability | P3 |

Do not implement all add-ons before the core is reliable. A finished and tested join-aware core is more valuable than many partially working integrations.

---

## 16. Revised implementation phases

Claude Code must update the existing implementation plan to use these phases.

### Phase 0 — Specification and compatibility review

- Read all project instructions/specifications.
- Update the architecture and ADRs for the revised product direction.
- Verify tested versions for Spark, Iceberg, Nessie, MinIO, PostgreSQL, and the catalog integration.
- Document whether the chosen local setup supports the required branch/write/merge workflow.
- Define schemas for change requests, impact contracts, index entries, plans, and certificates.
- Define deterministic synthetic demo data and exact expected partition sets for all mandatory scenarios.
- Do not begin feature coding until this phase's design artifacts are reviewed internally and tests can be stated precisely.

### Phase 1 — Local platform and data foundation

- Docker Compose stack starts reliably.
- Spark can read/write Iceberg tables through the selected catalog and object store.
- Deterministic synthetic dataset generation works.
- PostgreSQL migrations and health checks work.
- Seed model registry and impact contracts are loaded.

### Phase 2 — Contract-driven partition impact engine

- Implement typed impact contracts.
- Implement same-partition, rolling-window, calendar-bucket, global, and conservative rules.
- Implement fixed-point multi-hop propagation with impact provenance.
- Test read/write set calculations and boundaries.

### Phase 3 — Key-to-partition index and join-aware impact

- Build a real index from Spark/Iceberg data.
- Persist snapshot/version metadata and entries.
- Implement lookup, freshness validation, invalidation, and rebuild.
- Implement customer-key correction demo.
- Implement conservative stale-index fallback.
- Add negative tests for all unsafe index conditions.

### Phase 4 — Cost-based strategy optimizer

- Read actual Iceberg metadata where supported.
- Add historical metrics/configured throughput fallback.
- Compare selective, range, and full-table strategies.
- Implement deterministic valid-strategy selection.
- Persist estimates and actual measurements.

### Phase 5 — Candidate execution and publication safety

- Create isolated catalog reference for a run.
- Execute correct complete output partition replacements.
- Persist task state, retries, and recovery data.
- Detect stale production references.
- Block unsafe publication.

### Phase 6 — Correctness certification

- Implement independent reference recomputation.
- Implement canonical exact comparison for local demo scale.
- Verify untouched partitions and invariants.
- Implement fault injection.
- Generate JSON/Markdown correctness certificates.

### Phase 7 — UI, CLI, and API integration

- Build change request and impact screens first.
- Make read/write sets and join impact provenance prominent.
- Add strategy comparison, execution, validation, and certificate views.
- Add useful CLI commands for all demo paths.
- Ensure every visible control performs a real action.

### Phase 8 — Documentation, tests, and release hardening

- Add architecture, data model, ADRs, API docs, local setup, troubleshooting, and demo walkthrough.
- Run unit, integration, and end-to-end tests from a clean environment.
- Verify every README command.
- Capture measured benchmarks with environment/configuration details.
- Remove claims and screenshots not backed by working functionality.

---

## 17. Required architecture decisions (ADRs)

Claude Code must create/update ADRs for at least:

1. Why Reflow is an impact-analysis engine and not an orchestrator replacement.
2. Declarative impact contracts versus arbitrary code inference.
3. Key-to-partition index design, storage, and freshness model.
4. Join-aware impact semantics and supported join types.
5. Difference between read sets, logical affected rows, and physical output write sets.
6. Cost model and strategy-selection formula.
7. Correctness oracle design and its compute trade-offs.
8. Nessie/Iceberg isolation, branch merge, stale-head, and multi-table publication limits.
9. Local-first stack and pinned compatibility matrix.
10. Conservative fallback policy when metadata or semantics are unknown.

Each ADR should include context, considered options, decision, consequences, risks, and references to the implementation/tests that enforce the decision.

---

## 18. Documentation and Claude Code deliverables

In addition to the files requested by the original `CLAUDE.md`, ensure the repository contains updated versions of:

- `README.md` — revised product positioning and three end-to-end demos.
- `docs/ARCHITECTURE.md` — revised services and data flow.
- `docs/DATA_MODEL.md` — change requests, contracts, index, plans, runs, certificates.
- `docs/IMPACT_SEMANTICS.md` — formal partition and join-impact semantics with examples.
- `docs/KEY_PARTITION_INDEX.md` — build, freshness, invalidation, lookup, and fallback behavior.
- `docs/COST_MODEL.md` — formulas, inputs, confidence, and strategy-selection logic.
- `docs/CORRECTNESS_CERTIFICATION.md` — reference computation and comparison semantics.
- `docs/COMPATIBILITY.md` — pinned tested versions and supported capabilities.
- `docs/DEMO_WALKTHROUGH.md` — customer correction, source correction, logic change, stale index, and fault-injection scenarios.
- `docs/ADRs/` — the decisions listed above.
- `AGENTS.md` and `.claude/agents/` — maintain the model-routing policy defined in `CLAUDE.md`.

The original model policy remains in force: Haiku for low-effort exploration/docs/simple checks, Sonnet (medium) for normal coding and tests, and Opus only for difficult architecture, correctness, concurrency, compatibility, or hard debugging. Do not use Opus for routine work.

---

## 19. Resume and demo quality bar

The project should eventually support a truthful resume bullet such as:

> Built a join-aware partition impact engine for Spark/Iceberg lakehouses, using key-to-partition indexing to isolate affected fact partitions and propagate corrections through rolling aggregates; added cost-based recomputation and full-reference correctness certification.

This is a target description, not a claim that the features already exist. Only include implemented features and measured numbers after running the project.

Benchmark and record:

- total fact-table partitions;
- partitions containing the changed key(s);
- unrelated partitions excluded from the plan;
- selected output read/write partitions;
- selective versus full-table bytes read/written;
- estimate versus actual runtime and I/O;
- correctness-oracle result;
- behavior under stale-index fallback;
- behavior when the oracle detects an injected defect.

Do not invent scale, throughput, runtime, cost savings, or correctness percentages. Report hardware, data volume, Spark configuration, and benchmark mode alongside measurements.

---

## 20. Final acceptance decision

Reflow is ready to present as a portfolio project only when all of the following are true:

- It is clearly positioned as an impact-analysis/selective-recomputation engine, not a generic orchestrator.
- The join-aware customer correction scenario works end to end.
- The key-to-partition index is built from actual data and is snapshot-aware.
- Stale or incomplete index metadata causes a conservative fallback, never a smaller unsafe impact set.
- The planner distinguishes read sets from complete output write sets.
- Rolling-window and calendar propagation are correct and tested.
- The cost optimizer chooses among valid strategies and explains its decision.
- Candidate execution is isolated and publication is blocked when stale or invalid.
- The full-reference correctness oracle catches deliberately introduced omissions/errors.
- A reviewer can reproduce the local demo with free/open-source services by following the README.
- All resume claims are backed by working code and measured results.

**If a feature cannot be completed reliably, narrow its supported semantics and document the limitation. Do not simulate the feature in the UI or claim correctness that the implementation cannot establish.**
