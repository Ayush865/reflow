# API

The HTTP API is served by the `api` container on `http://127.0.0.1:8400` by default (`API_PORT`).
Most routes are under `/api/v1`. Health checks are at the root. Routers are in
`backend/src/reflow/api/`. Request bodies are defined in `api/schemas.py`, with
`ChangeRequest` in `domain/changes.py` and the plan document in `domain/planning/document.py`.

The CLI (`reflow`) and the web UI use only this API. The CLI commands are in `cli/main.py`.

There is no authentication. The optional `X-Reflow-User` header sets the actor recorded in the audit
trail. It defaults to `local-user`. See `docs/SECURITY.md`.

## Conventions

- **Lists.** `GET /changes`, `/plans`, `/runs` and `/audit` return `{"total", "items"}`. Pagination is
  `limit` (1 to 200, default 50) and `offset`.
- **Snapshot IDs** are strings. They exceed JavaScript's safe integer range.
- **Idempotency.** `POST /changes`, `POST /plans` and `POST /runs` accept an `Idempotency-Key` header
  (max 200 characters). A repeated key returns the stored object with status 200 instead of 201 or
  202. Reusing a key for a different request is 409 `conflict`.
- **Asynchronous work.** Demo operations, index rebuilds and run execution return 202. Poll
  `GET /api/v1/jobs/{job_id}` (demo, index) or `GET /api/v1/runs/{run_id}` (runs).
- **Unknown fields** in request bodies are rejected (`extra="forbid"`).

## Errors

Domain errors come back as:

```json
{"error": {"code": "stale_main_head", "message": "...", "details": {}}}
```

Validation errors from the request body return 422 with `code` `invalid_request` and
`details.problems`, a list of `{field, message}`.

| Code | HTTP | Raised for |
|---|---|---|
| `invalid_request` | 422 | Body does not match the schema. |
| `invalid_change_request` | 422 | Change does not fit its source model (unknown column, wrong key columns, unknown logic version). |
| `invalid_partition` | 422 | Partition text does not parse at the model's grain. |
| `invalid_key` | 422 | Key has a null, a float, a wrong type, or the wrong number of columns. |
| `invalid_manifest` | 422 | Manifest or contract error, including a changed contract without a version bump. |
| `cyclic_model_graph` | 422 | Dependency cycle. |
| `planning_error` | 422 | Planning cannot proceed: no metadata for a model, no partitions in any daily table, or a rebuild requested for an index no contract needs. |
| `not_found` | 404 | Change, plan, run, job, or model does not exist. |
| `conflict` | 409 | Idempotency key reused for a different request, registry changed since the plan, a second active run of the same plan, a publish that was interrupted and must be finished first, or a demo operation that does not fit the current data. |
| `invalid_state_transition` | 409 | Run action not allowed in its state. |
| `forbidden_origin` | 403 | The request came from another website, or used a host name that is not in `REFLOW_ALLOWED_HOSTS`. |
| `stale_main_head` | 409 | Production moved after the plan. |
| `publish_gate_failed` | 409 | Publish refused. The message and `details.reasons` list why. |
| `lease_lost` | 409 | Internal to the worker. Not normally seen over HTTP. |
| `spark_job_error` | 500 | A Spark job failed. |
| `infrastructure_error` | 503 | A dependency is unreachable, or the database is down. Retryable. |
| `reflow_error` | 400 | Any other domain error. |

Source: `backend/src/reflow/domain/errors.py`.

## Health and system

| Method and path | Purpose | Notes |
|---|---|---|
| `GET /health/live` | Process is up. | Returns `{"status": "ok"}`. |
| `GET /health/ready` | Database and catalog are reachable. | 200 when ok, otherwise 503 with the checks. A missing worker is reported but does not fail readiness. |
| `GET /api/v1/system/info` | Version, production branch and hash, demo mode, resource profile, queued jobs, live workers, checks, service addresses. | |
| `GET /api/v1/jobs/{job_id}` | State, result or error of a job. | 404 if unknown. |
| `GET /api/v1/audit` | Audit events, newest first. | Filters: `run_id`, `plan_id`, `change_id`, `event`. Paging. |
| `GET /api/v1/snapshots` | Table states Reflow has planned against, newest first. | Filter: `model_id`. `limit`. |

## Catalog

| Method and path | Purpose | Body and notes |
|---|---|---|
| `GET /api/v1/models` | Every model with upstream, downstream, logic timeline and table facts at the production hash. | Returns `catalog_hash`, `registry_fingerprint`, `models`. |
| `POST /api/v1/models/reload` | Re-read manifests and register new contract versions. | Returns the fingerprint and model count. Fails with `invalid_manifest` on a bad manifest. |
| `GET /api/v1/models/{model_id}` | One model. | 404 if unknown. |
| `GET /api/v1/lineage` | Nodes and edges, with contract id, version and rule. | |
| `GET /api/v1/contracts` | Contracts with every registered version. | |
| `POST /api/v1/contracts/validate` | Check a proposed manifest against the live registry. | Body `{"manifest": {...}}`. Nothing is stored. |
| `GET /api/v1/tables/{model_id}/partitions` | Partitions of a table at production, with files, bytes and rows. | |
| `GET /api/v1/indexes` | Each required key index: its current state, whether it is fresh, and its last 10 builds. | |
| `POST /api/v1/indexes/rebuild` | Queue a full rebuild. Returns 202 with `job_id`. | Body `{"model_id", "columns"}`. Refused with `planning_error` unless a contract needs that index. |
| `POST /api/v1/indexes/lookup` | Partitions containing each key, from a usable index only. | Body `{"model_id", "columns", "keys": [{col: value}]}`. Returns `usable`, `problem`, and `matches`. |

## Planning

| Method and path | Purpose | Body and notes |
|---|---|---|
| `POST /api/v1/changes` | Store a change request. Returns 201. | Body: a `ChangeRequest`. Fields: `change_type`, `source_model`, `reason`, and the fields the type needs (`changed_partitions`, `changed_keys`, `changed_columns`, `target_logic_version`, `scope_override`, `effective_from`, `effective_to`, `source_snapshot_id`, `requested_by`, `metadata`). Fields a type does not use are refused. |
| `GET /api/v1/changes` | Recent changes. | Paging. |
| `GET /api/v1/changes/{change_id}` | One change. | |
| `POST /api/v1/plans/preview` | Compute a plan for a change without storing it. | Body `{"change": {...}, "mode": "NORMAL" or "CONSERVATIVE"}`. Returns a plan document. |
| `POST /api/v1/plans` | Store a plan for a change at the current production hash. Returns 201. | Body `{"change_id", "mode"}`. |
| `GET /api/v1/plans` | Recent plans. | Paging. |
| `GET /api/v1/plans/{plan_id}` | The plan: totals, models, write, rewrite and read sets, strategies, indexes, warnings. | |
| `GET /api/v1/plans/{plan_id}/explain` | Why one partition of one model is in the plan. | Query `model_id`, `partition` (date). |
| `GET /api/v1/plans/{plan_id}/strategies` | Each recomputed model's strategy, rationale, and estimates. | |

Plans are immutable. The planning service does not write to the lakehouse. Plan creation records
observed table facts in `table_snapshot_registry`.

## Runs

| Method and path | Purpose | Body and notes |
|---|---|---|
| `POST /api/v1/runs` | Approve a plan and queue it. Returns 202. Never publishes. | Body `{"plan_id", "fault"}`. `fault` is `omit_partition`, `drop_row`, or null. Faults need demo mode. |
| `GET /api/v1/runs` | Recent runs with their change. | Filter `state`. Paging. |
| `GET /api/v1/runs/{run_id}` | One run: state, tasks by state, totals, measurements, production hash, `production_moved`, and `gate`. | `gate.open` is false when the run is not ready, production moved, or a blocker failed. It ignores warning acknowledgement: warnings are listed in `gate.warnings_to_acknowledge`. |
| `GET /api/v1/runs/{run_id}/tasks` | Tasks in order: model, partitions, state, attempts, metrics. | |
| `GET /api/v1/runs/{run_id}/logs` | Log lines. | `after` (last seen id), `limit` (up to 1000). |
| `GET /api/v1/runs/{run_id}/validations` | Every check result. | |
| `GET /api/v1/runs/{run_id}/diff` | Production and candidate metrics per partition, and the rows that really changed. | Filter `model_id`. |
| `GET /api/v1/runs/{run_id}/certificate` | The certificate. | `format=json` (default) or `markdown`. `download=true` sends a file. 404 until one exists. |
| `POST /api/v1/runs/{run_id}/cancel` | Stop a queued run now, or a running one at its next boundary. | |
| `POST /api/v1/runs/{run_id}/retry` | Requeue a failed run whose error is retryable. Returns 202. | |
| `POST /api/v1/runs/{run_id}/reject` | Reject a planned or ready run. | Body `{"reason"}` (3 to 2000 characters). |
| `POST /api/v1/runs/{run_id}/replan` | New plan for the same change, against current production. Returns 201. | |
| `POST /api/v1/runs/{run_id}/publish` | Move production to the certified commit. | Body `{"acknowledge_warnings": false}`. 200 with the run, or 409 `publish_gate_failed` or `stale_main_head`. Nothing changes on refusal. |

See [EXECUTION_AND_RECOVERY.md](EXECUTION_AND_RECOVERY.md) for states and the gate.

## Demo

Enabled when `REFLOW_DEMO_MODE` is true. Otherwise 404. Each returns 202 with `job_id`.

| Method and path | Body | Effect |
|---|---|---|
| `POST /api/v1/demo/seed` | `reset` (default false), `days`, `orders`, `customers`, `seed`, `end`, `late_pct`, `duplicate_pct` | Create the demo tables on `main`. Fails if they exist, unless `reset`. Refused while a run is active. |
| `POST /api/v1/demo/correct-customer` | `customer_id` (default `C101`), `region` (one of the five regions) | Moves a customer to another region on `main`. Result includes `change_request`. |
| `POST /api/v1/demo/append-orders` | `day`, `count` (1 to 1000) | Adds late orders on an old date. Makes the key index stale. |
| `POST /api/v1/demo/add-customer` | none | Commits an unrelated customer. Makes open plans stale. |
| `POST /api/v1/demo/inject-bad-order` | `day` | Adds an order event with no customer. |
| `POST /api/v1/demo/remove-bad-order` | none | Undoes `inject-bad-order`. |

## Curl walk-through: a customer correction

This follows `scripts/demo.sh a`. The host and the `X-Reflow-User` value are examples. Requires the
stack running (`make up`) and demo data seeded (`make seed`). `jq` is used for reading JSON.

```bash
API=http://127.0.0.1:8400/api/v1
H='Content-Type: application/json'

# 1. Upstream moves C101 to another region. The job result holds the change request.
JOB=$(curl -s -X POST $API/demo/correct-customer -H "$H" \
  -d '{"customer_id":"C101"}' | jq -r .job_id)
until [ "$(curl -s $API/jobs/$JOB | jq -r .state)" = SUCCEEDED ]; do sleep 1; done
CHANGE_REQ=$(curl -s $API/jobs/$JOB | jq .result.change_request)

# 2. Store the change request.
CHANGE=$(curl -s -X POST $API/changes -H "$H" -H "Idempotency-Key: $(uuidgen)" \
  -d "$CHANGE_REQ" | jq -r .change_id)

# 3. Plan. Read-only with respect to the lakehouse.
PLAN=$(curl -s -X POST $API/plans -H "$H" -H "Idempotency-Key: $(uuidgen)" \
  -d "{\"change_id\":\"$CHANGE\"}" | jq -r .plan_id)

# 4. Why is this date in the 30-day table?
curl -s "$API/plans/$PLAN/explain?model_id=gold.customer_revenue_30d&partition=2026-10-25" | jq .

# 5. Approve and queue. Never publishes.
RUN=$(curl -s -X POST $API/runs -H "$H" -H "Idempotency-Key: $(uuidgen)" \
  -d "{\"plan_id\":\"$PLAN\"}" | jq -r .run_id)

# 6. Wait for the run to stop, then read the checks.
while true; do
  STATE=$(curl -s $API/runs/$RUN | jq -r .state)
  case $STATE in READY_TO_PUBLISH|FAILED|STALE|CANCELLED|REJECTED|PUBLISHED) break ;; esac
  sleep 2
done
curl -s $API/runs/$RUN/validations | jq '.[] | {model_id, check_id, passed}'

# 7. Publish. The server re-checks every gate condition.
curl -s -X POST $API/runs/$RUN/publish -H "$H" -H 'X-Reflow-User: reviewer' \
  -d '{"acknowledge_warnings":false}' | jq '{state, published_hash}'

# 8. The certificate, as Markdown.
curl -s "$API/runs/$RUN/certificate?format=markdown"
```

Notes:

- Step 6 polls until the run is in a terminal or ready state. A `RUNNING` run has no `gate` yet.
- Step 7 answers 409 if a blocker or an unacknowledged warning remains. Read `details.reasons`.
- Each step makes a new `Idempotency-Key`. Send the same key again when you repeat a request that may have arrived: it returns the stored object.
