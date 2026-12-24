# Correctness certification

Certification decides whether a candidate branch may be published. It recomputes the affected tables
from scratch and compares every partition with the candidate, then runs the checks declared in the
manifests. The design is [ADR-0008](adr/0008-correctness-oracle.md). Code:
`backend/src/reflow/certification/` (`oracle.py`, `checks.py`, `certificate.py`), and the call site in
`backend/src/reflow/execution/executor.py` (`_certify`, `_compare_with_reference`).

## What the oracle recomputes

Scope (`Oracle.scope`): the change's source model, if it is a transform, plus every transform
downstream of it in the dependency graph. Disabled models are skipped. Sources are not recomputed.

The oracle:

- reads every input at the **base** commit, in full, not from the plan's read set;
- applies each partition's logic version from the logic timeline, the same way the executor does;
- builds all partitions of each scoped model (`_all_time`), not only the planned ones.

It does not read:

- the plan document, its write, rewrite or read sets, or its contracts' partition rules;
- any key index.

The change is used for two things only: the source model, and the last changed day, which feeds the
horizon. The horizon is the latest day present in any daily table connected to the changed one, or the changed day if later. The
oracle takes this from the data, not from the plan.

## Comparison semantics

`compare` in `oracle.py`:

- **Multiset.** Candidate rows get +1 and reference rows get -1, then rows are grouped on every
  manifest column. Groups with net zero disappear.
- **Nulls** compare equal, because grouping treats them as one value.
- **Duplicates** count. Two copies of a row differ from one copy.
- **Column order** does not matter. Columns are selected by name from the manifest.
- **Per partition.** What is left is grouped by the partition column. For each partition, `missing`
  is reference-only rows and `unexpected` is candidate-only rows.
- **Digests.** Row count and an order-independent sum of `xxhash64` values, for both sides, are
  recorded. The digests are for the certificate. Equality is decided by the multiset comparison.

Partition labels are dates, or `*` for an unpartitioned table.

## Checks

Each result has a `check_id`, a `category`, a `severity`, a pass or fail, a summary, and the measured
and expected values. Severity defaults to `BLOCKER`. A manifest check can declare `WARNING`.

### Certification checks

| `check_id` | Scope | Passes when | Failure means |
|---|---|---|---|
| `only_planned_tables_changed` | Whole run (`model_id` `*`) | The catalog diff between base and candidate names only planned tables. | A table outside the plan was written. |
| `untouched_partitions_unchanged` | Each planned model | Partitions outside the rewrite set point at the same data files as production. | A write reached a partition the plan did not rewrite. |
| `rewritten_partitions_match_reference` | Each planned model | Every difference from the reference is in a partition the plan rewrote. Empty is a pass. | A rewritten partition is wrong: rows are missing, extra, or duplicated. The execution or its transform is wrong. |
| `no_affected_partition_was_missed` | Each recomputed model | Every partition the plan left alone already equals the reference. | The plan missed a partition, or production already had an uncorrected defect there. |

`reference_checks` splits the reference differences by whether the plan claimed the partition. The two
checks mean different bugs. Both are `BLOCKER`.

### Quality checks

Declared in each model's `validation` list in `config/models/*.yaml`. They run on the rewritten
partitions of the candidate, and on the same partitions of production for comparisons.

| `check_id` | Manifest type | Passes when | Failure means |
|---|---|---|---|
| `schema_compatible` | Always run | Candidate columns match the manifest types, and no column of production was dropped. | The table's schema drifted from the manifest. |
| `not_null` | `not_null` | No nulls in the listed columns. | Null values in required columns. |
| `unique` | `unique` | No duplicated tuple of the listed columns. | Duplicate keys in a rewritten partition. |
| `partition_completeness` | `partition_completeness` | No partition with rows in production became empty, unless `allow_empty` is set. | Rows of a whole partition disappeared. |
| `row_count_drop` | `row_count_drop` | No partition loses more than `max_drop_pct` percent of its production rows. | A partition shrank too much. |
| *the declared `name`* | `expression` | Every row satisfies a boolean SQL expression. A null result counts as a violation. | Rows break a declared invariant. |
| `referential` | `referential` | Every key tuple exists in the referenced model's candidate table. | Orphaned keys. |

Example: `gold.daily_customer_revenue` declares an expression check named `net_revenue_adds_up`
(`net_revenue = gross_revenue - refunded - processing_fee`).

`metric_diff` also runs per rewritten partition, comparing production and candidate with the
manifest's `comparison_metrics`. Its output is stored as run diffs, not as checks.

### What blocks

- **Run fails** (`FAILED`, `validation_failed`) when any `BLOCKER` check fails.
- **Publish is refused** for any failed check that is `BLOCKER`. A failed `WARNING` blocks only
  when `REFLOW_WARNINGS_BLOCK_PUBLISH` is true. Otherwise it must be acknowledged at publish.
- **Publish is refused** when the run has no certification check at all.

The publish gate is in `publish_blockers` (`services/runs.py`).

## Fault injection

Only in demo mode. `create_run` refuses a fault otherwise. Two faults exist (`FAULTS`):

- **`omit_partition`**: before execution, one partition of the first model with at least two write
  partitions is removed from the plan, consistently, from the write, rewrite and contract sets and
  the tasks. The run then runs the smaller plan. The reference shows the omitted partition as
  different, and since the plan no longer claims it, `no_affected_partition_was_missed` fails.
- **`drop_row`**: the first row of the first task's output (ordered by primary key) is dropped before
  writing. The partition is inside the plan, so `rewritten_partitions_match_reference` fails.

The fault is recorded in the run (`fault`), and in the certificate (`injected_fault`). A faulted run
is excluded from cost calibration.

Tests: `integration/test_runs.py::test_injected_fault_fails_certification_and_cannot_be_published`,
`e2e/test_scenarios.py::test_sabotaged_run_is_caught_and_blocked`.

## Certificate

Built by `issue_certificate` from recorded facts. Nothing in it is recomputed. It is issued or replaced
at each step that changes a run's outcome: certification, cancellation, staleness, rejection, and
publish.

Storage: `correctness_certificates` row with `run_id`, `schema_version` (1), `body` (JSON), `content_hash`
(SHA-256 of the canonical JSON of `body`), `issued_at`.

Endpoint: `GET /api/v1/runs/{run_id}/certificate?format=json|markdown&download=true`.

### JSON body fields

| Field | Content |
|---|---|
| `schema` | `reflow.correctness-certificate` |
| `schema_version` | `1` |
| `run_id`, `outcome` | Run and its final state. |
| `certified` | True when at least one certification check exists and every `BLOCKER` check passes. |
| `injected_fault` | The fault name, or null. |
| `change` | The change request, with `change_id`. |
| `plan` | Plan id, fingerprint, registry fingerprint, confidence, mode, root scope, horizon, warnings. |
| `catalog` | Base hash, candidate branch and hash, published hash and time. |
| `input_snapshots` | Iceberg snapshot ID of each enabled model's table at the plan's base hash. |
| `models` | Per model: strategy, rationale, write set, rewritten, deferred, read set, and the contracts applied (id, version, rule, exact). |
| `key_indexes` | Per index: model, columns, whether used, problem, index id, snapshot. |
| `logic` | Logic timeline per model. |
| `tasks` | Each task: id, model, partitions, state, attempts, commit hash, input snapshots, metrics. |
| `measurements` | Estimated and actual seconds and bytes per model. |
| `reference_method` | A fixed sentence describing the reference. |
| `checks` | Every check: model, id, category, severity, passed, summary, measured, expected. |
| `history` | Audit events for the run: time, event, actor. |

The Markdown rendering (`render_markdown`) shows the verdict, hashes, partitions per model, key indexes,
estimate against actual, the reference method, and the checks table.

## Limits

- **The oracle shares transform code with the executor.** It proves selection and execution. It does
  not prove that the business logic is right. A transform bug is reproduced by both sides.
- **Its cost is about that of a full rebuild** of the downstream subgraph at the base hash
  ([ADR-0008](adr/0008-correctness-oracle.md)). The saving is in what is rewritten in production, not
  total compute.
- **No sampling.** A sample would be an estimate and must not be called certification.
- **Contracts are not checked.** The oracle ignores them. A contract that is too narrow shows up as a
  difference in a partition the plan did not rewrite.
- **Blocking failures stop a run.** A WARNING only needs acknowledgement, unless configured otherwise.

## Related

- [EXECUTION_AND_RECOVERY.md](EXECUTION_AND_RECOVERY.md): when certification runs and how publish uses it.
- [IMPACT_SEMANTICS.md](IMPACT_SEMANTICS.md): the stale-index and logic-change scenarios.
- [DATA_MODEL.md](DATA_MODEL.md): tables holding validation and certificate rows.
