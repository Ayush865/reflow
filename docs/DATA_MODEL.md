# Data model

Reflow's own state lives in Postgres 17, database `reflow`. The schema is defined in
`backend/src/reflow/persistence/models.py` and created by the first migration,
`backend/alembic/versions/0001_initial_schema.py`. Every later schema change must be an Alembic
migration. The lakehouse tables are not stored here. Their data is in Iceberg on MinIO, and Nessie
holds the commits.

JSONB holds documents that vary (manifests, plans, certificates). Columns that are queried are typed.

## Tables

| Table | Purpose | Notable constraints |
|---|---|---|
| `model_registry` | One row per model: enabled flag, layer, manifest JSON, logic timeline, registry fingerprint. Written by `sync_registry`, except the logic timeline, which only publishing changes. A model without a manifest is disabled, not deleted. | PK `model_id`. |
| `impact_contracts` | Current head of each contract: upstream, downstream, current version, active flag. | PK `contract_id`. Indexed on upstream and downstream. |
| `impact_contract_versions` | Every registered version of a contract, with a content hash and the body. | PK (`contract_id`, `version`). A changed body under an existing version is refused at sync. |
| `change_requests` | Typed change requests as submitted, with reason and requester. | PK `change_id`. `idempotency_key` unique. |
| `table_snapshot_registry` | Per model and catalog hash: Iceberg snapshot, partition spec, partition, file, byte and row counts. | Unique (`catalog_hash`, `model_id`). |
| `key_partition_indexes` | One row per index build: status, snapshot, partition spec, key column types, normalization version, counts, error. | Check: status is BUILDING, COMPLETE or FAILED. Index on (`model_id`, `columns`, `created_at`). |
| `key_partition_index_entries` | One row per normalized key: parallel arrays `partitions` and `row_counts`. | PK (`index_id`, `normalized_key`). Cascade delete with the index. |
| `impact_plans` | Immutable plan: change, status, confidence, mode, base hash, registry fingerprint, plan fingerprint, full document. `supersedes` points to the plan it replaces. | PK `plan_id`. `idempotency_key` unique. Indexed on `change_id`, `plan_fingerprint`, `created_at`. |
| `impact_partitions` | Flattened partition sets of a plan, one row per range: role (`contract`, `write`, `rewrite`, `deferred`, `read`), model, grain, range start and end. | Index on (`plan_id`, `model_id`, `role`). Cascade delete. |
| `impact_paths` | Propagation paths per model, with the contracts along each path. | Cascade delete. |
| `strategy_estimates` | One row per model and strategy: validity, selected flag, partitions, bytes, seconds, unscaled seconds. | Unique (`plan_id`, `model_id`, `strategy`). |
| `execution_runs` | A run: plan, state, run fingerprint, branch, base hash, candidate hash, published hash, approver, fault, the executed plan document, error. | PK `run_id`. `branch` unique. `idempotency_key` unique. Partial unique index `uq_one_active_run` on `run_fingerprint` where state is active. |
| `execution_tasks` | One row per task of a run: model, partitions, state, attempts, commit hash, input snapshots, metrics. | Unique (`run_id`, `seq`). Cascade delete. |
| `run_logs` | Log lines of a run, with an autoincrement `id` used as a cursor. | Index on (`run_id`, `id`). |
| `validation_results` | One row per check result: model, check id, category, severity, passed, summary, measured, expected. | Index on (`run_id`, `id`). |
| `run_diffs` | Per model and partition: production metrics (`before`) and candidate metrics (`after`), and `rows_changed`: rows removed and added against production, with one example of each. | PK (`run_id`, `model_id`, `partition`). |
| `run_measurements` | Estimated and actual seconds and bytes for each recomputed model of a run. Source of the calibration ratio. | PK (`run_id`, `model_id`). |
| `correctness_certificates` | The certificate body, its SHA-256 content hash, schema version and issue time. | PK `run_id`. |
| `jobs` | Durable job queue: kind, payload, state, attempts, lease owner, lease epoch, lease expiry, availability, result, error. | Index on (`state`, `available_at`). |
| `worker_heartbeats` | Last-seen time and current job of each worker. | PK `worker_id`. |
| `audit_events` | Append-only record of changes, plans, runs, index builds, and demo requests. | Trigger `audit_append_only` rejects UPDATE, DELETE and TRUNCATE. |

`alembic_version` is also present, as managed by Alembic.

### Foreign keys and cascades

- `execution_runs.plan_id` → `impact_plans.plan_id`. Runs are not cascade-deleted with plans.
- `impact_plans.change_id` → `change_requests.change_id`.
- Plan detail tables cascade from `impact_plans`. Task, log, validation and diff rows cascade from
  `execution_runs` (`run_measurements` and the certificate do not declare a cascade).
- `audit_events` has no foreign keys, so its rows survive any deletion.

## Constraints that carry meaning

- **One active run per plan.** `uq_one_active_run` makes a second active run of the same
  `run_fingerprint` a database error. `create_run` turns that error into a 409 that names the active
  run. The run fingerprint is the hash of the plan fingerprint, base hash and fault. See
  [EXECUTION_AND_RECOVERY.md](EXECUTION_AND_RECOVERY.md#what-happens-if).
- **Append-only audit.** The trigger is created in the first migration. The audit table itself only
  gets inserts from `persistence/db.py` (`audit`).
- **Contract versions.** `impact_contract_versions` stores one body per (contract, version). If a
  manifest changes a contract without raising its version, `sync_registry` raises
  `invalid_manifest`. Past plans keep pointing at the text they were made with.
- **Key index status.** Only a `COMPLETE` index can be used. A build is marked complete in the same
  transaction as its entries. See [KEY_PARTITION_INDEX.md](KEY_PARTITION_INDEX.md).
- **Immutable plans.** `impact_plans` rows are written once. A new catalog state means a new plan that
  points back through `supersedes`.

## Relations

```mermaid
erDiagram
  change_requests ||--o{ impact_plans : "has"
  impact_plans ||--o{ impact_partitions : "has"
  impact_plans ||--o{ impact_paths : "has"
  impact_plans ||--o{ strategy_estimates : "has"
  impact_plans ||--o{ execution_runs : "approved as"
  impact_plans o|--o| impact_plans : "supersedes"
  execution_runs ||--o{ execution_tasks : "has"
  execution_runs ||--o{ run_logs : "has"
  execution_runs ||--o{ validation_results : "has"
  execution_runs ||--o{ run_diffs : "has"
  execution_runs ||--o{ run_measurements : "has"
  execution_runs ||--o| correctness_certificates : "certified by"
  key_partition_indexes ||--o{ key_partition_index_entries : "has"
  impact_contracts ||--o{ impact_contract_versions : "has"
  model_registry {
    text model_id PK
    jsonb spec
  }
  execution_runs {
    text run_id PK
    text plan_id FK
    text state
    text branch UK
  }
```

`jobs`, `worker_heartbeats`, `table_snapshot_registry` and `audit_events` have no foreign keys to the
rest of the schema. They are linked by ids stored in JSON or by plain columns.

## Related

- [ARCHITECTURE.md](ARCHITECTURE.md)
- [EXECUTION_AND_RECOVERY.md](EXECUTION_AND_RECOVERY.md)
- [CORRECTNESS_CERTIFICATION.md](CORRECTNESS_CERTIFICATION.md): certificate JSON fields.
- [ADR-0004](adr/0004-key-partition-index.md): why index entries are one row per key.
- [ADR-0011](adr/0011-durable-queue-in-postgres.md): why jobs are rows.
